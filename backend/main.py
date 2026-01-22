import asyncio
import json
import uvicorn
import redis.asyncio as redis
import os
import random
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import Dict, List, Set, Optional, Tuple

from tichu_logic import GameState, GamePhase, Player

app = FastAPI()

origins_env = os.getenv("ALLOWED_ORIGINS", "*")     # 환경 변수에서 ORIGINS를 읽어오고, 없으면 기본값으로 "*" 사용
origins_list = origins_env.split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

REDIS_GAME_CHANNEL = "tichu_game_events"
REDIS_TIMER_CHANNEL = "__keyspace@0__:timer:*"

local_connections: Dict[str, Dict[str, WebSocket]] = {}

REDIS_HOST = os.getenv("REDIS_HOST", "redis-svc")
REDIS_PORT = os.getenv("REDIS_PORT", "6379") # 추가
REDIS_URL = f"redis://{REDIS_HOST}:{REDIS_PORT}" # 포트 번호 포함

async def get_redis():
    try:
        r = await redis.from_url(REDIS_URL)
        yield r
        await r.aclose()
    except Exception as e:
        print(f"Redis connection failed (Host: {REDIS_HOST}): {e}")
        yield None

async def get_game_state(game_id: str, r: redis.Redis) -> Optional[GameState]:
    game_data = await r.get(f"game:{game_id}")
    if game_data:
        try:
            game_dict = json.loads(game_data)
            return GameState.from_dict(game_dict)
        except Exception as e:
            print(f"JSON load or from_dict failed for {game_id}: {e}")
            print(f"Deleting corrupted game data for game_id: {game_id}")
            await r.delete(f"game:{game_id}")
            return None
    return None

async def set_game_state(game_id: str, game: GameState, r: redis.Redis):
    try:
        await r.set(f"game:{game_id}", json.dumps(game.to_dict()))
    except Exception as e:
        print(f"JSON dump or to_dict failed for {game_id}: {e}")

async def delete_game_state(game_id: str, r: redis.Redis):
    await r.delete(f"game:{game_id}")
    timer_keys = [key async for key in r.scan_iter(f"timer:*:{game_id}:*")]
    if timer_keys:
        await r.delete(*timer_keys)

async def start_redis_timer(r: redis.Redis, timer_type: str, game_id: str, duration_sec: int, context_key: str = "default"):
    key = f"timer:{timer_type}:{game_id}:{context_key}"
    await r.setex(key, duration_sec, "timeout")

async def cancel_redis_timer(r: redis.Redis, timer_type: str, game_id: str, context_key: str = "default"):
    key = f"timer:{timer_type}:{game_id}:{context_key}"
    await r.delete(key)

# --- (신규/수정) 현재 활성화된 타이머 정보를 가져오는 헬퍼 함수 ---
async def get_current_timer_info(game_id: str, r: redis.Redis) -> Tuple[Optional[str], Optional[int]]:
    """ 현재 게임 ID에 대한 활성화된 타이머 정보를 가져옵니다. """
    async for key_name in r.scan_iter(f"timer:*:{game_id}:*"):
        try:
            ttl = await r.ttl(key_name)
            if ttl > 0:
                key_name_str = key_name.decode('utf-8')
                parts = key_name_str.split(':')
                if len(parts) >= 2:
                    timer_type = parts[1]
                    return timer_type, ttl
        except Exception as e:
            print(f"Error getting timer info for key {key_name}: {e}")
    return None, None
# --- 신규 함수 끝 ---

async def publish_game_update(game_id: str, r: redis.Redis):
    await r.publish(REDIS_GAME_CHANNEL, json.dumps({
        "type": "game_state_update",
        "game_id": game_id
    }))

async def publish_message(game_id: str, message: dict, r: redis.Redis):
    await r.publish(REDIS_GAME_CHANNEL, json.dumps({
        "type": "broadcast_message",
        "game_id": game_id,
        "message": message
    }))

async def publish_to_player(game_id: str, player_name: str, message: dict, r: redis.Redis):
    await r.publish(REDIS_GAME_CHANNEL, json.dumps({
        "type": "personal_message",
        "game_id": game_id,
        "player_name": player_name,
        "message": message
    }))

# --- (수정) broadcast_game_state_locally 함수 ---
async def broadcast_game_state_locally(game_id: str, r_conn: redis.Redis):
    if game_id not in local_connections: return
    game = await get_game_state(game_id, r_conn)
    if not game: return
    
    # --- (수정) 타이머 정보 조회 ---
    timer_type, remaining_time = await get_current_timer_info(game_id, r_conn)
    
    for player_name, ws in list(local_connections.get(game_id, {}).items()):
        if player_name in game.players:
            state_for_player = game.get_full_game_state_for_player(player_name)
            try:
                # --- (수정) 타이머 정보 포함하여 전송 ---
                await ws.send_json({
                    "type": "game_state_update",
                    "state": state_for_player,
                    "timer_type": timer_type,       
                    "remaining_time": remaining_time 
                })
                # --- 수정 끝 ---
            except Exception:
                pass
# --- 수정 끝 ---

async def broadcast_message_locally(game_id: str, message: dict):
    if game_id not in local_connections: return
    for ws in list(local_connections.get(game_id, {}).values()):
        try: await ws.send_json(message)
        except Exception: pass

async def send_to_player_locally(game_id: str, player_name: str, message: dict):
    if game_id in local_connections and player_name in local_connections[game_id]:
        try: await local_connections[game_id][player_name].send_json(message)
        except Exception: pass

# --- (수정) Redis Pub/Sub 리스너 (무한 재시도 추가) ---
async def redis_subscriber_task(unused_arg):
    print("Starting Redis Subscriber Task with auto-reconnect...")
    while True: # [외부 루프] 연결이 끊겨도 계속 재시도
        r_sub = None
        try:
            r_sub = await redis.from_url(REDIS_URL)
            await r_sub.ping() # 연결 테스트
            print("Redis Pub/Sub connected successfully.")
            
            async with r_sub.pubsub() as pubsub:
                await pubsub.subscribe(REDIS_GAME_CHANNEL)
                await pubsub.psubscribe(REDIS_TIMER_CHANNEL)
                
                while True: # [내부 루프] 메시지 수신
                    try:
                        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                        if message is None: continue
                        
                        channel = message['channel'].decode('utf-8')
                        data = message['data'].decode('utf-8')

                        if channel == REDIS_GAME_CHANNEL:
                            msg_data = json.loads(data)
                            game_id = msg_data.get("game_id")
                            r_action = await redis.from_url(REDIS_URL)
                            try:
                                if msg_data["type"] == "game_state_update":
                                    await broadcast_game_state_locally(game_id, r_action)
                                elif msg_data["type"] == "broadcast_message":
                                    await broadcast_message_locally(game_id, msg_data["message"])
                                elif msg_data["type"] == "personal_message":
                                    await send_to_player_locally(game_id, msg_data["player_name"], msg_data["message"])
                            finally:
                                await r_action.aclose()

                        elif channel.startswith(REDIS_TIMER_CHANNEL[:-1]) and data == "expired":
                            key_name = channel.split(':', 1)[1]
                            parts = key_name.split(':')
                            if len(parts) < 3: continue
                            timer_type, game_id = parts[1], parts[2]
                            context_key = parts[3] if len(parts) > 3 else "default"
                            
                            r_action = await redis.from_url(REDIS_URL)
                            try:
                                await handle_timer_expiration(timer_type, game_id, context_key, r_action)
                            finally:
                                await r_action.aclose()
                                
                    except (redis.exceptions.ConnectionError, asyncio.TimeoutError) as e:
                        print(f"Redis connection lost during subscription ({e}). Reconnecting...")
                        break 
                    except Exception as e:
                        print(f"Error processing message: {e}")

            await r_sub.aclose() 

        except Exception as e:
            print(f"Redis Subscriber failed to connect: {e}. Retrying in 5 seconds...")
            await asyncio.sleep(5)

@app.on_event("startup")
async def startup_event():
    try:
        r = await redis.from_url(REDIS_URL)
        await r.config_set("notify-keyspace-events", "Ex") # 만료(Expired) 이벤트 활성화
        await r.aclose()
        print("Successfully enabled Redis keyspace notifications.")
    except Exception as e:
        print(f"Failed to enable keyspace notifications: {e}")
    
    asyncio.create_task(redis_subscriber_task(None))

# --- 타이머 만료 핸들러 ---
async def handle_timer_expiration(timer_type: str, game_id: str, context_key: str, r: redis.Redis):
    game = await get_game_state(game_id, r)
    if not game: return
    print(f"[Timer Expired] Type: {timer_type}, Game: {game_id}, Context: {context_key}")

    original_phase = game.game_phase

    if timer_type == "next_round":
        if game.game_phase == GamePhase.ROUND_SCOREG:
            game.start_new_round()
            await set_game_state(game_id, game, r)
            await process_game_phase_change(game, game_id, r)
        return
    elif timer_type == "cleanup":
        await delete_game_state(game_id, r)
        return

    phase_changed = False

    if timer_type == "turn" and game.game_phase == GamePhase.PLAYING:
        player_name = context_key
        if game.current_turn_player_name == player_name:
            game.pass_turn(player_name)
            phase_changed = (game.game_phase != original_phase)
            await set_game_state(game_id, game, r)
            await publish_message(game_id, {"type": "info", "message": f"{player_name}님이 시간 초과로 자동 패스했습니다."}, r)

    elif timer_type == "grand_tichu" and game.game_phase == GamePhase.GRAND_TICHU_CALL:
        player_name = context_key
        if player_name in game.players and game.players[player_name].has_called_grand is None:
            if game.call_grand_tichu(player_name, False): phase_changed = True
            await set_game_state(game_id, game, r)

    elif timer_type == "exchange" and game.game_phase == GamePhase.EXCHANGE:
        player_name = context_key
        if player_name in game.players and not game.players[player_name].exchange_cards:
            if game.submit_exchange_cards(player_name, []): phase_changed = True
            await set_game_state(game_id, game, r)

    elif timer_type == "reveal" and game.game_phase == GamePhase.REVEAL_CARDS:
        game.start_game_play()
        phase_changed = True
        await set_game_state(game_id, game, r)

    elif timer_type == "dragon_pass" and game.game_phase == GamePhase.DRAGON_PASS:
        winner_name = context_key
        if game.dragon_pending_winner == winner_name:
            opponents = game.get_opponents(winner_name)
            if opponents:
                target_opponent = random.choice(opponents)
                if game.pass_dragon_trick(winner_name, target_opponent.name):
                    phase_changed = True
                    await set_game_state(game_id, game, r)
                    await publish_message(game_id, {"type": "info", "message": f"{winner_name}님이 시간 초과로 {target_opponent.name}님에게 용 트릭을 넘겼습니다."}, r)
            else:
                 game.game_phase = GamePhase.PLAYING
                 game.dragon_pending_winner = None
                 game.current_turn_player_name = winner_name
                 game.round_starter_name = winner_name
                 phase_changed = True
                 await set_game_state(game_id, game, r)

    if phase_changed or (game.game_phase != original_phase):
        await process_game_phase_change(game, game_id, r)
    elif timer_type in ["grand_tichu", "exchange"]:
        await publish_game_update(game_id, r)

async def process_game_phase_change(game: GameState, game_id: str, r: redis.Redis):
    await publish_game_update(game_id, r)

    if game.game_phase == GamePhase.GRAND_TICHU_CALL:
        await publish_message(game_id, {"type": "info", "message": "8장 배분. 30초 내 라지티츄를 선언하세요."}, r)
        for player_name in game.players:
            if game.players[player_name].has_called_grand is None:
                await start_redis_timer(r, "grand_tichu", game_id, 30, player_name)
    elif game.game_phase == GamePhase.EXCHANGE:
        await publish_message(game_id, {"type": "info", "message": "14장 배분. 30초 내 교환할 카드 3장을 선택하세요."}, r)
        for player_name in game.players:
            if not game.players[player_name].exchange_cards:
                await start_redis_timer(r, "exchange", game_id, 30, player_name)
    elif game.game_phase == GamePhase.REVEAL_CARDS:
        for player_name, player in game.players.items():
            await publish_to_player(game_id, player_name, {"type": "reveal_cards", "cards": player.received_cards}, r)
        await start_redis_timer(r, "reveal", game_id, 3)
    elif game.game_phase == GamePhase.PLAYING:
        turn_player = game.current_turn_player_name
        if turn_player:
            await publish_message(game_id, {"type": "info", "message": f"{turn_player}님의 턴입니다."}, r)
            await start_redis_timer(r, "turn", game_id, 30, turn_player)
    elif game.game_phase == GamePhase.DRAGON_PASS:
        winner_name = game.dragon_pending_winner
        if winner_name:
            await publish_to_player(game_id, winner_name, {"type": "dragon_pass_request", "message": "점수를 넘길 상대를 선택하세요."}, r)
            await start_redis_timer(r, "dragon_pass", game_id, 10, winner_name)
    elif game.game_phase == GamePhase.ROUND_SCOREG:
        winner_team = -1
        if game.team_scores[0] > game.team_scores[1]: winner_team = 0
        elif game.team_scores[1] > game.team_scores[0]: winner_team = 1

        if game.team_scores[0] >= 1000 or game.team_scores[1] >= 1000:
            await publish_message(game_id, {"type": "game_over", "winner_team": winner_team, "scores": game.team_scores}, r)
            await start_redis_timer(r, "cleanup", game_id, 10)
        else:
            await publish_message(game_id, {"type": "round_score", "scores": game.team_scores}, r)
            await start_redis_timer(r, "next_round", game_id, 5)

# (신규) /healthz 엔드포인트 (K8s Probe용)
@app.get("/healthz")
async def health_check(r: redis.Redis = Depends(get_redis)):
    if not r:
        raise HTTPException(status_code=503, detail="Redis connection failed (get_redis)")
    try:
        await r.ping()
        return {"status": "ok"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Redis connection failed (ping): {e}")

@app.websocket("/ws/{game_id}/{player_name}")
async def websocket_endpoint(
    websocket: WebSocket,
    game_id: str,
    player_name: str,
    r_dep: redis.Redis = Depends(get_redis)
):
    if not r_dep:
        await websocket.accept()
        await websocket.send_json({"type": "error", "message": "Redis 서버에 연결할 수 없습니다."})
        await websocket.close()
        return

    await websocket.accept()
    if game_id not in local_connections: local_connections[game_id] = {}
    local_connections[game_id][player_name] = websocket

    r_conn = await redis.from_url(REDIS_URL)

    try:
        game = await get_game_state(game_id, r_conn)
        is_new_game = False
        if not game:
            game = GameState(game_id)
            is_new_game = True

        if player_name not in game.players and len(game.players) >= 4:
            await websocket.send_json({"type": "error", "message": "방이 꽉 찼습니다."})
            raise WebSocketDisconnect(code=1008, reason="Room full")

        player = game.players.get(player_name)
        if not player:
            player = game.add_player(player_name)
            if player is None:
                await websocket.send_json({"type": "error", "message": "플레이어를 추가할 수 없습니다 (중복 이름?)."})
                raise WebSocketDisconnect(code=1008, reason="Failed to add player")
            await set_game_state(game_id, game, r_conn)
            await publish_message(game_id, {"type": "info", "message": f"플레이어 '{player.name}' (팀 {player.team}) 입장."}, r_conn)
        else:
            await publish_message(game_id, {"type": "info", "message": f"플레이어 '{player.name}' (팀 {player.team}) 재입장."}, r_conn)

        start_condition = len(game.players) == 4 and all(p.is_ready for p in game.players.values())
        if is_new_game or (game.game_phase == GamePhase.WAITING_FOR_READY and start_condition):
             if start_condition and game.game_phase == GamePhase.WAITING_FOR_READY:
                 game.start_new_round()
                 await set_game_state(game_id, game, r_conn)
             await process_game_phase_change(game, game_id, r_conn)
        # --- (수정) 재접속 시 타이머 정보도 함께 전송 ---
        else: 
            state_for_player = game.get_full_game_state_for_player(player_name)
            timer_type, remaining_time = await get_current_timer_info(game_id, r_conn) 
            await websocket.send_json({
                "type": "game_state_update",
                "state": state_for_player,
                "timer_type": timer_type,       # <-- 추가
                "remaining_time": remaining_time # <-- 추가
            })
        # --- 수정 끝 ---

        while True:
            data = await websocket.receive_json()
            action = data.get("action")
            current_game = await get_game_state(game_id, r_conn)
            if not current_game: break

            phase_changed = False
            original_phase = current_game.game_phase
            needs_update_only = False

            if action == "ready" and current_game.game_phase == GamePhase.WAITING_FOR_READY:
                if current_game.player_ready(player_name): phase_changed = True
                else: needs_update_only = True
            elif action == "call_grand_tichu" and current_game.game_phase == GamePhase.GRAND_TICHU_CALL:
                await cancel_redis_timer(r_conn, "grand_tichu", game_id, player_name)
                if current_game.call_grand_tichu(player_name, data.get("call")): phase_changed = True
                else: needs_update_only = True
            elif action == "exchange_cards" and current_game.game_phase == GamePhase.EXCHANGE:
                await cancel_redis_timer(r_conn, "exchange", game_id, player_name)
                if current_game.submit_exchange_cards(player_name, data.get("cards")): phase_changed = True
                else: needs_update_only = True
            elif action == "call_small_tichu" and current_game.game_phase == GamePhase.PLAYING:
                if current_game.call_small_tichu(player_name):
                    await publish_message(game_id, {"type": "info", "message": f"{player_name}님이 스몰 티츄를 선언했습니다!"}, r_conn)
                    needs_update_only = True
            elif action == "play_cards" and current_game.game_phase == GamePhase.PLAYING:
                if current_game.current_turn_player_name != player_name:
                    await send_to_player_locally(game_id, player_name, {"type": "error", "message": "당신의 턴이 아닙니다."})
                    continue
                await cancel_redis_timer(r_conn, "turn", game_id, player_name)
                success, message, animation = current_game.play_cards(player_name, data.get("cards"))
                if success:
                    if animation == "DG": await publish_message(game_id, {"type": "play_animation", "anim": "dog-run"}, r_conn)
                    phase_changed = (current_game.game_phase != original_phase)
                else:
                    await send_to_player_locally(game_id, player_name, {"type": "error", "message": message})
                    await start_redis_timer(r_conn, "turn", game_id, 30, player_name)
                    continue
            elif action == "pass_turn" and current_game.game_phase == GamePhase.PLAYING:
                if current_game.current_turn_player_name != player_name:
                    await send_to_player_locally(game_id, player_name, {"type": "error", "message": "당신의 턴이 아닙니다."})
                    continue
                await cancel_redis_timer(r_conn, "turn", game_id, player_name)
                current_game.pass_turn(player_name)
                phase_changed = (current_game.game_phase != original_phase)
            elif action == "pass_dragon_trick" and current_game.game_phase == GamePhase.DRAGON_PASS:
                await cancel_redis_timer(r_conn, "dragon_pass", game_id, player_name)
                if current_game.pass_dragon_trick(player_name, data.get("target_name")): phase_changed = True
                else: await send_to_player_locally(game_id, player_name, {"type": "error", "message": "유효하지 않은 대상입니다."})

            await set_game_state(game_id, current_game, r_conn)

            if phase_changed or (current_game.game_phase != original_phase):
                await process_game_phase_change(current_game, game_id, r_conn)
            elif needs_update_only:
                await publish_game_update(game_id, r_conn)

    except WebSocketDisconnect as e:
        print(f"[{game_id}] Player {player_name} disconnected. Code: {e.code}, Reason: {e.reason}")
    except Exception as e:
        print(f"[{game_id}] Error for {player_name}: {e}")
    finally:
        if game_id in local_connections:
            local_connections[game_id].pop(player_name, None)
            if not local_connections[game_id]: local_connections.pop(game_id, None)

        final_game = await get_game_state(game_id, r_conn)
        if final_game:
            player_left = final_game.players.pop(player_name, None)
            if player_name in final_game.turn_order: final_game.turn_order.remove(player_name)

            if not final_game.players:
                print(f"[{game_id}] Room is empty. Deleting game state.")
                await delete_game_state(game_id, r_conn)
            elif player_left:
                is_player_turn = final_game.game_phase == GamePhase.PLAYING and final_game.current_turn_player_name == player_name
                await set_game_state(game_id, final_game, r_conn)
                await publish_message(game_id, {"type": "info", "message": f"플레이어 '{player_name}'의 연결이 끊겼습니다."}, r_conn)
                if is_player_turn:
                    print(f"[{game_id}] Passing turn for disconnected player {player_name}")
                    final_game.players_passed.append(player_name)
                    next_player = final_game.get_next_player(player_name)
                    while next_player in final_game.players_passed:
                        if next_player == final_game.current_pile_owner:
                            final_game._handle_trick_win()
                            break
                        next_player = final_game.get_next_player(next_player)
                    else:
                        final_game.current_turn_player_name = next_player
                    await set_game_state(game_id, final_game, r_conn)
                    await process_game_phase_change(final_game, game_id, r_conn)
                else:
                    await publish_game_update(game_id, r_conn)
        
        if r_conn: await r_conn.aclose()

if __name__ == "__main__":
    port = int(os.getenv("PORT", 80))               # 환경 변수 "PORT"가 있으면 쓰고, 없으면 80번을 기본으로 사용
    uvicorn.run(app, host="0.0.0.0", port=port)
# backend/tichu_logic.py
import random
import time
import json # (신규) JSON 직렬화용
from enum import Enum
from typing import List, Dict, Optional, Tuple, Any # (수정) Any 추가

# --- 카드 상수 ---
SUITS = ['S', 'H', 'D', 'C']
RANKS = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A']
SPECIAL_CARDS = ['MJ', 'DG', 'PX', 'DR'] 
FULL_DECK = [f"{r}{s}" for s in SUITS for r in RANKS] + SPECIAL_CARDS

CARD_VALUES = {
    'MJ': 1, 'PX': 1.5, 'DG': 0, 'DR': 15,
    '2': 2, '3': 3, '4': 4, '5': 5, '6': 6, '7': 7, '8': 8, '9': 9, '10': 10,
    'J': 11, 'Q': 12, 'K': 13, 'A': 14
}
CARD_PLAY_VALUES = {
    'MJ': 1, '2': 2, '3': 3, '4': 4, '5': 5, '6': 6, '7': 7, '8': 8, '9': 9, '10': 10,
    'J': 11, 'Q': 12, 'K': 13, 'A': 14, 'DR': 15
}
CARD_POINTS = {
    '5': 5, '10': 10, 'K': 10, 'DR': 25, 'PX': -25
}

# --- 게임 상태 ---
class GamePhase(Enum):
    WAITING_FOR_PLAYERS = 0
    WAITING_FOR_READY = 1
    GRAND_TICHU_CALL = 2
    DEAL_REST = 3
    EXCHANGE = 4
    REVEAL_CARDS = 5
    PLAYING = 6
    DRAGON_PASS = 7
    ROUND_SCOREG = 8

class Player:
    def __init__(self, name: str, team: int):
        self.name: str = name
        self.team: int = team
        self.hand: List[str] = []
        self.is_ready: bool = False
        self.has_called_grand: Optional[bool] = None
        self.has_called_small: bool = False
        self.exchange_cards: Dict[str, str] = {}
        self.received_cards: List[str] = []
        self.has_acknowledged_reveal: bool = False
        self.has_played_first_card: bool = False

    # --- (신규) JSON 직렬화 메서드 ---
    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "team": self.team,
            "hand": self.hand,
            "is_ready": self.is_ready,
            "has_called_grand": self.has_called_grand,
            "has_called_small": self.has_called_small,
            "exchange_cards": self.exchange_cards,
            "received_cards": self.received_cards,
            "has_acknowledged_reveal": self.has_acknowledged_reveal,
            "has_played_first_card": self.has_played_first_card,
        }

    # --- (신규) JSON 역직렬화 메서드 ---
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Player':
        player = cls(data["name"], data["team"])
        player.hand = data["hand"]
        player.is_ready = data["is_ready"]
        player.has_called_grand = data["has_called_grand"]
        player.has_called_small = data["has_called_small"]
        player.exchange_cards = data["exchange_cards"]
        player.received_cards = data["received_cards"]
        player.has_acknowledged_reveal = data["has_acknowledged_reveal"]
        player.has_played_first_card = data["has_played_first_card"]
        return player

class GameState:
    def __init__(self, game_id: str):
        self.game_id: str = game_id
        self.players: Dict[str, Player] = {}
        self.turn_order: List[str] = []
        self.game_phase: GamePhase = GamePhase.WAITING_FOR_PLAYERS
        self.deck: List[str] = []
        self.team_scores: List[int] = [0, 0]
        
        self.current_turn_player_name: Optional[str] = None
        self.current_pile: List[str] = []
        self.current_pile_combo: Optional[Tuple] = None
        self.current_pile_owner: Optional[str] = None
        self.players_passed: List[str] = []
        self.round_starter_name: Optional[str] = None
        
        self.player_ranks: List[str] = []
        self.trick_pile: Dict[str, List[str]] = {}
        self.dragon_pending_winner: Optional[str] = None

    # --- (신규) JSON 직렬화 메서드 ---
    def to_dict(self) -> Dict[str, Any]:
        return {
            "game_id": self.game_id,
            "players": {name: p.to_dict() for name, p in self.players.items()},
            "turn_order": self.turn_order,
            "game_phase": self.game_phase.name, # Enum -> 이름(str)
            "deck": self.deck,
            "team_scores": self.team_scores,
            "current_turn_player_name": self.current_turn_player_name,
            "current_pile": self.current_pile,
            "current_pile_combo": self.current_pile_combo,
            "current_pile_owner": self.current_pile_owner,
            "players_passed": self.players_passed,
            "round_starter_name": self.round_starter_name,
            "player_ranks": self.player_ranks,
            "trick_pile": self.trick_pile,
            "dragon_pending_winner": self.dragon_pending_winner,
        }

    # --- (신규) JSON 역직렬화 메서드 ---
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'GameState':
        game = cls(data["game_id"])
        game.players = {name: Player.from_dict(p_data) for name, p_data in data["players"].items()}
        game.turn_order = data["turn_order"]
        game.game_phase = GamePhase[data["game_phase"]] # 이름(str) -> Enum
        game.deck = data["deck"]
        game.team_scores = data["team_scores"]
        game.current_turn_player_name = data["current_turn_player_name"]
        game.current_pile = data["current_pile"]
        # (주의) Tuple은 JSON으로 직렬화/역직렬화 시 List로 변환될 수 있음
        game.current_pile_combo = tuple(data["current_pile_combo"]) if data["current_pile_combo"] else None
        game.current_pile_owner = data["current_pile_owner"]
        game.players_passed = data["players_passed"]
        game.round_starter_name = data["round_starter_name"]
        game.player_ranks = data["player_ranks"]
        game.trick_pile = data.get("trick_pile", {name: [] for name in game.players})
        game.dragon_pending_winner = data["dragon_pending_winner"]
        return game

    # --- (이하 게임 로직 코드는 이전과 동일) ---
    def _sort_hand(self, hand: List[str]) -> List[str]:
        def sort_key(card):
            if card in CARD_VALUES: return CARD_VALUES[card]
            rank = card[:-1] if card.startswith('10') else card[0]
            return CARD_VALUES.get(rank, 0)
        hand.sort(key=sort_key)
        return hand

    def _get_card_value(self, card: str) -> float:
        if card in CARD_VALUES: return CARD_VALUES[card]
        rank = card[:-1] if card.startswith('10') else card[0]
        return CARD_VALUES.get(rank, 0)

    def _get_combination(self, cards: List[str]) -> Optional[Tuple]:
        num_cards = len(cards)
        if num_cards == 0: return None
        px_count = cards.count('PX')
        if px_count == 0:
            if num_cards >= 5:
                is_st, val, suit = self._is_straight(cards, check_suit=True)
                if is_st: return ('BOMB_STFLUSH', val, num_cards)
            if num_cards == 4:
                vals = [self._get_card_value(c) for c in cards]
                if len(set(vals)) == 1 and vals[0] > 1: return ('BOMB_4', vals[0], 4)
        if num_cards == 5:
            val = self._is_full_house(cards, px_count)
            if val: return ('FULL_HOUSE', val, 5)
        if num_cards == 3:
            vals = [self._get_card_value(c) for c in cards if c != 'PX']
            if px_count == 0 and len(set(vals)) == 1: return ('TRIPLE', vals[0], 3)
            if px_count == 1 and len(set(vals)) == 1: return ('TRIPLE', vals[0], 3)
            if px_count == 2 and len(vals) == 1: return ('TRIPLE', vals[0], 3)
        if num_cards >= 5:
            is_st, val, _ = self._is_straight(cards, px_count=px_count)
            if is_st: return ('STRAIGHT', val, num_cards)
        if num_cards == 2:
            vals = [self._get_card_value(c) for c in cards if c != 'PX']
            if px_count == 0 and len(set(vals)) == 1: return ('PAIR', vals[0], 2)
            if px_count == 1 and len(vals) == 1: return ('PAIR', vals[0], 2)
        if num_cards == 1:
            card = cards[0]
            if card == 'DG': return ('SINGLE', 0, 1)
            if card == 'PX': return ('SINGLE_PX', 0, 1)
            val = self._get_card_value(card)
            return ('SINGLE', val, 1)
        return None

    def _is_straight(self, cards: List[str], px_count: int = 0, check_suit: bool = False) -> Tuple[bool, float, Optional[str]]:
        num_cards = len(cards)
        if num_cards < 5: return False, 0, None
        vals = sorted([self._get_card_value(c) for c in cards if c != 'PX'])
        suits = [c[-1] for c in cards if c not in SPECIAL_CARDS]
        if check_suit:
            if px_count > 0 or len(set(suits)) != 1: return False, 0, None
            suit = suits[0]
        else: suit = None
        px_needed = 0
        if not vals:
            if px_count == 5: return True, 6, None
            else: return False, 0, None
        expected_val = vals[0]
        if 1 in vals or 15 in vals: return False, 0, None
        for val in vals:
            if val == expected_val: expected_val += 1
            elif val > expected_val:
                px_needed += (val - expected_val)
                expected_val = val + 1
            elif val < expected_val: return False, 0, None
        if px_needed <= px_count:
            highest_val = vals[-1]
            px_remaining = px_count - px_needed
            highest_val += px_remaining
            if highest_val > 14: return False, 0, None
            return True, highest_val, suit
        return False, 0, None

    def _is_full_house(self, cards: List[str], px_count: int) -> float:
        if len(cards) != 5: return 0
        vals = [self._get_card_value(c) for c in cards if c != 'PX']
        counts = {}
        for v in vals: counts[v] = counts.get(v, 0) + 1
        if px_count == 0:
            if len(counts) == 2 and (3 in counts.values() and 2 in counts.values()):
                for v, c in counts.items():
                    if c == 3: return v
        if px_count == 1:
            if len(counts) == 2 and list(counts.values()) == [2, 2]: return max(counts.keys())
            if len(counts) == 2 and (3 in counts.values() and 1 in counts.values()):
                for v, c in counts.items():
                    if c == 3: return v
        if px_count == 2:
             if len(counts) == 2 and list(counts.values()) == [1, 1]: return max(counts.keys())
        return 0

    def _is_valid_play(self, cards: List[str], pile: List[str]) -> Tuple[bool, str, Optional[Tuple]]:
        # (주의) player 객체 접근 전에 self.players에 player_name이 있는지 확인하는 로직이 필요할 수 있음 (main.py에서 처리)
        player = self.players[self.current_turn_player_name]
        if "DG" in cards and len(cards) > 1: return False, "개(DG) 카드는 단독으로만 낼 수 있습니다.", None
        if "DR" in cards and len(cards) > 1: return False, "용(DR) 카드는 단독으로만 낼 수 있습니다.", None
        played_combo = self._get_combination(cards)
        if played_combo is None: return False, "유효하지 않은 족보입니다.", None
        played_type, played_val, played_len = played_combo
        if player.name == self.round_starter_name and not player.has_played_first_card:
            if "MJ" in player.hand and "MJ" not in cards:
                return False, "첫 턴에는 새(MJ)를 포함한 족보를 내야 합니다.", None
        if not pile:
            if played_type == 'SINGLE_PX': return False, "봉황(PX)은 선(첫 족보)으로 낼 수 없습니다.", None
            return True, "성공", played_combo
        pile_combo = self.current_pile_combo
        if pile_combo is None: return False, "바닥 카드 족보를 알 수 없습니다.", None
        pile_type, pile_val, pile_len = pile_combo
        is_played_bomb = played_type.startswith('BOMB')
        is_pile_bomb = pile_type.startswith('BOMB')
        if is_played_bomb:
            if is_pile_bomb:
                if played_type != pile_type: return played_type == 'BOMB_STFLUSH', "더 높은 폭탄만 낼 수 있습니다.", played_combo
                if played_len != pile_len: return played_len > pile_len, "더 긴 스플 폭탄만 낼 수 있습니다.", played_combo
                return played_val > pile_val, "더 높은 폭탄만 낼 수 있습니다.", played_combo
            else: return True, "성공", played_combo
        if is_pile_bomb and not is_played_bomb: return False, "폭탄은 폭탄으로만 잡을 수 있습니다.", None
        if played_type == 'SINGLE_PX':
            if pile_type.startswith('SINGLE'):
                played_val = pile_val + 0.5
                if pile_val >= 14: return False, "봉황(PX)으로 A 또는 용(DR)을 잡을 수 없습니다.", None
                played_combo = ('SINGLE', played_val, 1)
                played_type, played_len = 'SINGLE', 1
            else: return False, "봉황(PX) 싱글은 싱글 족보에만 낼 수 있습니다.", None
        if played_type != pile_type: return False, "같은 종류의 족보만 낼 수 있습니다.", None
        if played_len != pile_len: return False, "같은 길이의 족보만 낼 수 있습니다.", None
        if played_val > pile_val: return True, "성공", played_combo
        else: return False, "더 높은 족보를 내야 합니다.", None

    def _sum_card_points(self, cards: List[str]) -> int:
        score = 0
        for card in cards:
            if card in CARD_POINTS: score += CARD_POINTS[card]
            elif card[:-1] == '10' or card[0] == '5' or card[0] == 'K': score += CARD_POINTS.get(card[0], 0)
        return score

    def _apply_tichu_scores(self, scores: Dict[int, int]) -> Dict[int, int]:
        for player in self.players.values():
            if not self.player_ranks: continue
            is_first = (self.player_ranks[0] == player.name)
            if player.has_called_grand: scores[player.team] += 200 if is_first else -200
            if player.has_called_small: scores[player.team] += 100 if is_first else -100
        return scores

    def _calculate_round_score(self) -> Tuple[int, int]:
        if len(self.player_ranks) != 4: return (0, 0)
        p1 = self.players[self.player_ranks[0]]
        p2 = self.players[self.player_ranks[1]]
        p3 = self.players[self.player_ranks[2]]
        p4 = self.players[self.player_ranks[3]]
        team_scores = {0: 0, 1: 0}
        if p1.team == p2.team:
            team_scores[p1.team] = 200
            team_scores = self._apply_tichu_scores(team_scores)
            return (team_scores[0], team_scores[1])
        p1_ts = self._sum_card_points(self.trick_pile.get(p1.name, []))
        team_scores[p1.team] += p1_ts
        p2_ts = self._sum_card_points(self.trick_pile.get(p2.name, []))
        team_scores[p2.team] += p2_ts
        p3_ts = self._sum_card_points(self.trick_pile.get(p3.name, []))
        team_scores[p3.team] += p3_ts
        p3_hs = self._sum_card_points(p3.hand)
        team_scores[p1.team] += p3_hs
        p4_hs = self._sum_card_points(p4.hand)
        team_scores[p1.team] += p4_hs
        p4_ts = self._sum_card_points(self.trick_pile.get(p4.name, []))
        team_scores[p1.team] += p4_ts
        team_scores = self._apply_tichu_scores(team_scores)
        return (team_scores[0], team_scores[1])

    def _find_mahjong_starter(self) -> str:
        for player in self.players.values():
            if "MJ" in player.hand: return player.name
        return self.turn_order[0] if self.turn_order else "" # (수정) 빈 리스트 방지

    def add_player(self, player_name: str) -> Optional[Player]:
        if player_name in self.players or len(self.players) >= 4: return None
        team = 0 if len(self.players) % 2 == 0 else 1
        player = Player(name=player_name, team=team)
        self.players[player_name] = player
        self.turn_order.append(player_name)
        if len(self.players) == 4: self.game_phase = GamePhase.WAITING_FOR_READY
        return player

    def player_ready(self, player_name: str) -> bool:
        if player_name in self.players: self.players[player_name].is_ready = True
        all_ready = len(self.players) == 4 and all(p.is_ready for p in self.players.values())
        if all_ready:
            self.start_new_round()
            return True
        return False
    
    def start_new_round(self):
        self.deck = list(FULL_DECK); random.shuffle(self.deck)
        self.current_pile = []; self.current_pile_combo = None; self.current_pile_owner = None
        self.players_passed = []; self.player_ranks = []; self.dragon_pending_winner = None
        self.trick_pile = {name: [] for name in self.players} # (수정) 나간 유저 제외
        for player in self.players.values():
            player.hand = [self.deck.pop() for _ in range(8)]; player.hand = self._sort_hand(player.hand)
            player.is_ready = False; player.has_called_grand = None; player.has_called_small = False
            player.has_played_first_card = False; player.exchange_cards = {}; player.received_cards = []
            player.has_acknowledged_reveal = False
        self.game_phase = GamePhase.GRAND_TICHU_CALL

    def call_grand_tichu(self, player_name: str, call: bool) -> bool:
        if player_name in self.players and self.players[player_name].has_called_grand is None:
             self.players[player_name].has_called_grand = call
        all_called = len(self.players) == 4 and all(p.has_called_grand is not None for p in self.players.values())
        if all_called:
            self.deal_remaining_cards()
            return True
        return False

    def deal_remaining_cards(self):
        for player in self.players.values():
            player.hand.extend([self.deck.pop() for _ in range(6)])
            player.hand = self._sort_hand(player.hand)
        self.game_phase = GamePhase.EXCHANGE

    def submit_exchange_cards(self, player_name: str, cards: List[str]) -> bool:
        player = self.players.get(player_name) # (수정) 나간 유저 방지
        if not player or player.exchange_cards: return False
        if not cards or len(cards) != 3 or any(c not in player.hand for c in cards):
            cards = random.sample(player.hand, 3) if len(player.hand) >= 3 else player.hand # (수정) 3장 미만 방지
            while len(cards) < 3: cards.append("dummy") # (임시) 부족하면 더미 추가
        
        teammate = self.get_teammate(player_name)
        opponents = self.get_opponents(player_name)
        if not teammate or not opponents: return False # 플레이어 부족

        exchange_map = {
            teammate.name: cards[0],
            opponents[0].name: cards[1],
            opponents[1].name: cards[2],
        }
        player.exchange_cards = exchange_map
        for card in cards:
            if card in player.hand: player.hand.remove(card)
        
        # (수정) 나간 유저 제외하고 교환 완료 체크
        all_exchanged = len(self.players) == 4 and all(p.exchange_cards for p in self.players.values())
        if all_exchanged:
            self.process_card_exchange()
            return True
        return False

    def process_card_exchange(self):
        for receiver_name, receiver_player in self.players.items():
            received = []
            for sender_name, sender_player in self.players.items():
                if receiver_name in sender_player.exchange_cards:
                    card = sender_player.exchange_cards[receiver_name]
                    if card != "dummy": received.append(card) # 더미 제외
            receiver_player.received_cards = received
            receiver_player.hand.extend(received)
            receiver_player.hand = self._sort_hand(receiver_player.hand)
        self.game_phase = GamePhase.REVEAL_CARDS

    def acknowledge_reveal(self, player_name: str) -> bool:
        if player_name in self.players: self.players[player_name].has_acknowledged_reveal = True
        all_acknowledged = len(self.players) == 4 and all(p.has_acknowledged_reveal for p in self.players.values())
        if all_acknowledged:
            self.start_game_play()
            return True
        return False

    def start_game_play(self):
        self.game_phase = GamePhase.PLAYING
        self.current_turn_player_name = self._find_mahjong_starter()
        self.round_starter_name = self.current_turn_player_name
        
    def call_small_tichu(self, player_name: str) -> bool:
        player = self.players.get(player_name)
        if player and not player.has_played_first_card:
            player.has_called_small = True
            return True
        return False

    def play_cards(self, player_name: str, cards: List[str]) -> Tuple[bool, str, Optional[str]]:
        player = self.players.get(player_name)
        if not player: return False, "플레이어가 존재하지 않습니다.", None
        if player_name != self.current_turn_player_name: return False, "당신의 턴이 아닙니다.", None
        for card in cards:
            if card not in player.hand: return False, "손에 없는 카드가 포함되어 있습니다.", None
        is_valid, message, combo = self._is_valid_play(cards, self.current_pile)
        if not is_valid: return False, message, None
        player.has_played_first_card = True; animation_trigger = None
        for card in cards:
            if card in player.hand: player.hand.remove(card)
        if "DG" in cards:
            self.current_pile = []; self.current_pile_combo = None; self.current_pile_owner = None
            self.players_passed = [p.name for p in self.players.values() if not p.hand] # 손 턴 사람만 남김
            teammate = self.get_teammate(player_name)
            self.current_turn_player_name = teammate.name if teammate else self.get_next_player(player_name) # (수정) 팀원 없으면 다음 사람
            animation_trigger = "DG"
            while self.current_turn_player_name in self.players_passed: # 이미 손 턴 사람이면 건너뛰기
                 self.current_turn_player_name = self.get_next_player(self.current_turn_player_name)
                 if self.current_turn_player_name == player_name: break # 한 바퀴 돌았으면 종료
            self.round_starter_name = self.current_turn_player_name
        else:
            self.current_pile = cards; self.current_pile_combo = combo; self.current_pile_owner = player_name
            self.current_turn_player_name = self.get_next_player(player_name)
            while self.current_turn_player_name in self.players_passed:
                if self.current_turn_player_name == self.current_pile_owner: break
                self.current_turn_player_name = self.get_next_player(self.current_turn_player_name)
        if not player.hand:
            self.player_ranks.append(player_name)
            self.players_passed.append(player_name)
            if len(self.player_ranks) == 3:
                last_player = [p for p in self.turn_order if p not in self.player_ranks and p in self.players] # (수정) 나간 유저 제외
                if last_player: self.player_ranks.append(last_player[0])
                self.end_round()
        if self.current_turn_player_name == self.current_pile_owner: self._handle_trick_win()
        return True, "성공", animation_trigger

    def pass_turn(self, player_name: str) -> bool:
        if player_name != self.current_turn_player_name: return False
        self.players_passed.append(player_name)
        self.current_turn_player_name = self.get_next_player(player_name)
        while self.current_turn_player_name in self.players_passed:
            if self.current_turn_player_name == self.current_pile_owner:
                self._handle_trick_win()
                break
            self.current_turn_player_name = self.get_next_player(self.current_turn_player_name)
        return True

    def _handle_trick_win(self):
        if self.current_pile_owner is None or self.current_pile_owner not in self.players: # (수정) 나간 유저 방지
            self.current_pile = []; self.current_pile_combo = None; self.current_pile_owner = None # 초기화만
            self.players_passed = [p.name for p in self.players.values() if not p.hand]
            # 다음 턴은 마지막 카드 낸 사람 대신 그 다음 사람
            self.current_turn_player_name = self.get_next_player(self.current_turn_player_name or self.turn_order[0])
            while self.current_turn_player_name in self.players_passed: # 이미 손 턴 사람이면 건너뛰기
                 self.current_turn_player_name = self.get_next_player(self.current_turn_player_name)
            self.round_starter_name = self.current_turn_player_name
            return
            
        self.trick_pile.setdefault(self.current_pile_owner, []).extend(self.current_pile)
        is_dragon_trick = "DR" in self.current_pile
        self.current_pile = []; self.current_pile_combo = None
        self.players_passed = [p.name for p in self.players.values() if not p.hand]
        if is_dragon_trick:
            self.game_phase = GamePhase.DRAGON_PASS
            self.dragon_pending_winner = self.current_pile_owner
            self.current_turn_player_name = self.current_pile_owner
        else:
            self.current_turn_player_name = self.current_pile_owner
            self.round_starter_name = self.current_turn_player_name
        self.current_pile_owner = None

    def pass_dragon_trick(self, player_name: str, target_opponent_name: str) -> bool:
        if self.game_phase != GamePhase.DRAGON_PASS: return False
        if player_name != self.dragon_pending_winner: return False
        p_winner = self.players.get(player_name)
        p_target = self.players.get(target_opponent_name)
        if not p_winner or not p_target or p_winner.team == p_target.team: return False
        trick = self.trick_pile.get(player_name, [])
        self.trick_pile.setdefault(target_opponent_name, []).extend(trick)
        self.trick_pile[player_name] = []
        self.game_phase = GamePhase.PLAYING
        self.dragon_pending_winner = None
        self.current_turn_player_name = player_name
        self.round_starter_name = player_name
        return True

    def end_round(self):
        self.game_phase = GamePhase.ROUND_SCOREG
        # 점수 계산 전에 player_ranks가 4명이 아니면 채우기 (나간 사람 고려)
        if len(self.player_ranks) < 4:
             remaining = [p for p in self.turn_order if p in self.players and p not in self.player_ranks]
             self.player_ranks.extend(remaining) # 남은 순서대로 추가

        if len(self.player_ranks) == 4: # 4명이 채워졌을 때만 점수 계산
             team0_score, team1_score = self._calculate_round_score()
             self.team_scores[0] += team0_score
             self.team_scores[1] += team1_score
        else:
             print(f"!WARN: Cannot calculate score, ranks incomplete: {self.player_ranks}")


    def get_teammate(self, player_name: str) -> Optional[Player]: # (수정) Optional 반환
        if player_name not in self.turn_order: return None
        idx = self.turn_order.index(player_name)
        teammate_idx = (idx + 2) % len(self.turn_order) # (수정) 현재 인원 기준
        if teammate_idx >= len(self.turn_order): return None
        teammate_name = self.turn_order[teammate_idx]
        return self.players.get(teammate_name)

    def get_opponents(self, player_name: str) -> List[Player]:
        opponents = []
        if player_name not in self.turn_order: return opponents
        idx = self.turn_order.index(player_name)
        num_players = len(self.turn_order)
        opp1_idx = (idx + 1) % num_players
        opp2_idx = (idx + 3) % num_players
        
        opp1_name = self.turn_order[opp1_idx]
        opp1 = self.players.get(opp1_name)
        if opp1: opponents.append(opp1)
        
        # 4명 미만일 경우 opp2가 opp1과 같거나 자기 자신일 수 있음
        if opp2_idx != opp1_idx and opp2_idx != idx:
            opp2_name = self.turn_order[opp2_idx]
            opp2 = self.players.get(opp2_name)
            if opp2: opponents.append(opp2)
            
        return opponents

    def get_next_player(self, player_name: str) -> str:
        if not self.turn_order or player_name not in self.turn_order:
             return self.turn_order[0] if self.turn_order else "" # (수정) 예외 처리
        idx = self.turn_order.index(player_name)
        next_idx = (idx + 1) % len(self.turn_order) # (수정) 현재 인원 기준
        return self.turn_order[next_idx]

    def get_full_game_state_for_player(self, player_name: str) -> dict:
        player_perspectives = {"self": None, "teammate": None, "opp_left": None, "opp_right": None}
        
        # (수정) 플레이어가 없거나 turn_order가 비었을 때 기본 상태 반환
        if player_name not in self.players or not self.turn_order:
            base_state = {
                "game_id": self.game_id, "game_phase": self.game_phase.name,
                "team_scores": self.team_scores, "current_turn": None,
                "pile": [], "pile_owner": None, "players_passed": [],
                "players": player_perspectives, "dragon_pending_winner": None,
                "round_score_details": None
            }
            if player_name in self.players:
                 p_data = self.players[player_name]
                 player_perspectives["self"] = {
                     "name": player_name, "card_count": len(p_data.hand), "team": p_data.team,
                     "has_called_grand": p_data.has_called_grand, "has_called_small": p_data.has_called_small,
                     "hand": p_data.hand
                 }
            return base_state

        my_idx = self.turn_order.index(player_name) if player_name in self.turn_order else -1
        num_players = len(self.turn_order)
        
        for i in range(num_players):
            p_name = self.turn_order[i]
            p_data = self.players.get(p_name)
            if not p_data:
                public_data = {"name": p_name + " (나감)", "card_count": 0, "team": -1, "has_called_grand": False, "has_called_small": False}
            else:
                public_data = {
                    "name": p_data.name, "card_count": len(p_data.hand), "team": p_data.team,
                    "has_called_grand": p_data.has_called_grand, "has_called_small": p_data.has_called_small,
                }
            
            relative_pos = (i - my_idx + num_players) % num_players # 0:self, 1:right, 2:teammate, 3:left

            if relative_pos == 0: # self
                if p_data: public_data["hand"] = p_data.hand
                player_perspectives["self"] = public_data
            elif num_players == 4 and relative_pos == 2: # teammate (4명일 때만)
                player_perspectives["teammate"] = public_data
            elif num_players > 2 and relative_pos == (num_players - 1): # opp_left (3명 이상)
                 player_perspectives["opp_left"] = public_data
            elif num_players > 1 and relative_pos == 1: # opp_right (2명 이상)
                 player_perspectives["opp_right"] = public_data
            # (수정) 2~3명 게임 시 teammate/opp_left/right가 중복될 수 있으나 일단 다 채움

        round_score_details = None
        if self.game_phase == GamePhase.ROUND_SCOREG and len(self.player_ranks) == 4:
            round_score_details = {"ranks": self.player_ranks, "scores": self._calculate_round_score()}

        return {
            "game_id": self.game_id, "game_phase": self.game_phase.name,
            "team_scores": self.team_scores, "current_turn": self.current_turn_player_name,
            "pile": self.current_pile, "pile_owner": self.current_pile_owner,
            "players_passed": self.players_passed, "players": player_perspectives,
            "dragon_pending_winner": self.dragon_pending_winner,
            "round_score_details": round_score_details
        }


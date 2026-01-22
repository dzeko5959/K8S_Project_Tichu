# 1. 베이스 이미지 선택
FROM nginx:1.25-alpine

# 2. Nginx 설정 파일 복사
# 웹소켓 프록시 설정이 담긴 nginx.conf를 적용
COPY nginx.conf /etc/nginx/conf.d/default.conf

# 3. 모든 정적 파일 복사
# index.html과 images/ 폴더를 한 번에 복사
COPY . /usr/share/nginx/html/

# 4. 포트 노출
EXPOSE 80

# 5. 실행 명령어
CMD ["nginx", "-g", "daemon off;"]
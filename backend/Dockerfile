# 1. 베이스 이미지 선택
FROM python:3.10-slim

# 2. 환경 변수 설정
ENV PYTHONUNBUFFERED=1

# 3. 작업 디렉토리 설정
WORKDIR /app

# 4. 의존성 파일 복사 및 설치
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 5. 소스 코드 복사
COPY . .

# 6. 포트 명시 (문서화 용도)
EXPOSE 80

# 7. 실행 명령어 설정
# main.py 파일 내부의 app 객체를 80번 포트로 실행
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "80"]
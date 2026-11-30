@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist .env (
  echo 缺少 .env 文件, 请先复制 .env.example 为 .env 并填写
  exit /b 1
)
docker compose up -d
echo 服务已启动: http://localhost:8000
echo 运行看板:   http://localhost:8000/stats

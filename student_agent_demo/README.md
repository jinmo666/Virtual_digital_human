# 虚拟学生智能体仿真台 · Student Agent Gym（Phase 1）

面向「知之课堂」教育世界模型与数字人老师训练优化的**独立学生端仿真服务与可视化工作台**。

## 核心特点（第一阶段）
- **独立项目 + 零侵入双端联通**：运行在 `8001`（FastAPI）与 `5174`（Vue 3 + TS），与教师端 Demo（`8000` / `5173`）端口错开，支持「独立演示」与「直连知之课堂 8000」一键切换。
- **双层大脑解耦架构**：
  - **感知过滤器（`perception.py`）**：单轮讲解过长或连问多问时触发工作记忆截断与认知过载。
  - **慢思考认知决策脑（`cognitive_brain.py`）**：维护四维认知 + 三维情感隐藏真值、三态知识边界防火墙、抗讨好惯性阈值、假懂（Pseudo-Understanding）判定与受控学习曲线跃迁。
  - **快思考口语表达脑 + Guardrail（`speaker_brain.py`）**：输出简短自然的八年级口语，后置强拦截未学超纲词与 AI 书面套话。
- **标准 Gym 训练接口**：对外暴露 `POST /api/env/reset`、`POST /api/env/step`、`GET /api/env/report/{session_id}`，可直接用于后续老师模型批量评测、SFT 数据采集与 RL 奖励信号计算。
- **数据库平滑演进**：基于 SQLAlchemy 2.0 封装，默认 SQLite（零安装启动），改 `.env` 中 `DATABASE_URL` 即可无缝切换 MySQL / PostgreSQL。

## 快速启动

### 1. 启动后端（端口 `8001`）
```powershell
cd e:\TS_agent\student_agent_demo
.\.venv\Scripts\uvicorn.exe backend.main:app --host 127.0.0.1 --port 8001 --reload
```

### 2. 启动前端（端口 `5174`）
```powershell
cd e:\TS_agent\student_agent_demo\web
pnpm install
pnpm run dev
```

打开 http://127.0.0.1:5174/ 即可体验：
- **独立演示模式**：无需启动教师端，即可使用「推进一轮互动」、手动老师输入及 4 个高拟真压力测试按钮（抗讨好 / 假懂 / 认知过载 / `x=0` 精准脚手架）。
- **双屏联动模式**：同时启动 `e:\TS_agent\Virtual_digital_human`（`8000` + `5173`），在学生端顶部切换到「直连知之课堂（8000）」，左右分屏实时联动并对比“学生真实认知分 vs 老师端估计分”。

## 运行单元测试
```powershell
cd e:\TS_agent\student_agent_demo
.\.venv\Scripts\python.exe -m pytest -v
```

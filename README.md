# 📡 GitHub 星标飙升每日雷达 (`github-star-radar`)

零服务器成本的 GitHub 前沿项目监控工具：每天自动抓取 **当天 / 近 7 天 / 近 30 天** 星标快速增长的项目，调用**多模型全能路由**（支持任意自定义中转与自动故障降级）生成中文解读，同时推送到**个人微信**并自动更新 **GitHub Pages 静态 Web 看板**。

---

## 核心特性

1. **三周期全面覆盖**：同时抓取 `今日飙升 (daily)`、`近 7 天 (weekly)`、`近 30 天 (monthly)` Trending 榜单，并结合 GitHub Search API 补充近期新建的高星黑马项目。
2. **多模型全能接口（不被单一厂商锁死）**：
   - 同时支持 **OpenAI 兼容协议**（DeepSeek / OpenAI / 硅基流动 / OpenRouter / 通义千问 / 智谱 / Kimi / **任意第三方自定义中转站**）与 **Google Gemini 原生协议**（也支持中转 `base_url`）。
   - 按优先级自动故障转移（某个模型限流、欠费或挂掉时无缝切下一个），支持单节点连续失败熔断，所有模型不可用时优雅降级为原始简介。
   - 内置 7 天本地解读缓存（`docs/data/repo_cache.json`），同一仓库不重复消耗 Token。
3. **个人微信推送 + 免费静态 Web UI**：
   - 兼容 **PushPlus（推送加）** 与 **Server酱（Turbo 版）**，每天早上直接推送到个人微信。
   - 自动更新 `docs/` 静态看板，开启 GitHub Pages 后手机/电脑随时切换 1天 / 7天 / 30天、筛选语言、搜索与回看历史日报。

---

## 一、快速部署到 GitHub（零服务器，5 分钟上线）

### 第 1 步：推送代码到你的 GitHub 仓库
在 GitHub 新建一个仓库（公开或私有均可），将本项目推送上去：

```bash
cd github-star-radar
git init
git add .
git commit -m "init: github star radar"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<你的仓库名>.git
git push -u origin main
```

### 第 2 步：开启静态 Web UI（GitHub Pages）
1. 打开你的 GitHub 仓库 → **Settings** → 左侧 **Pages**。
2. **Build and deployment** → Source 选择 `Deploy from a branch`。
3. Branch 选择 `main`，目录选择 **`/docs`**，点击 **Save**。
4. 等待约 1 分钟，页面顶部会显示你的专属访问地址，例如：`https://<你的用户名>.github.io/<你的仓库名>/`。

### 第 3 步：配置密钥（GitHub Secrets）
进入仓库 **Settings → Secrets and variables → Actions → New repository secret**，按需添加：

#### ① 看板链接与个人微信推送
| Secret 名称 | 说明 |
| :--- | :--- |
| `SITE_URL` | 填第 2 步拿到的 GitHub Pages 网址，微信推送底部会自动附带直达链接 |
| `PUSHPLUS_TOKEN` | **推荐**：前往 [pushplus.plus](https://www.pushplus.plus/) 微信扫码登录后获取 Token |
| `SERVERCHAN_SENDKEY` | 可选：前往 [sct.ftqq.com](https://sct.ftqq.com/) 获取 SendKey（与 PushPlus 二选一或同时用） |

#### ② 大模型配置（两种方式任选其一，支持随时增删换模型）

**方式 A：万能自定义 JSON（最推荐，想加几个中转/模型都行）**  
新建一个 Secret 叫 `LLM_PROVIDERS_JSON`，填入 JSON 数组，系统会严格按数组顺序依次尝试、失败自动切换下一个：

```json
[
  {
    "name": "我的中转站1",
    "type": "openai_compatible",
    "base_url": "https://your-relay-1.example.com/v1",
    "api_key": "sk-xxxxxxxx",
    "model": "gpt-4o-mini"
  },
  {
    "name": "DeepSeek官方",
    "type": "openai_compatible",
    "base_url": "https://api.deepseek.com/v1",
    "api_key": "sk-yyyyyyyy",
    "model": "deepseek-chat"
  },
  {
    "name": "Gemini备用",
    "type": "gemini",
    "base_url": "https://generativelanguage.googleapis.com/v1beta",
    "api_key": "AIzaSyzzzzzzzz",
    "model": "gemini-2.5-flash"
  }
]
```

**方式 B：直接填单个通道的 Secret（不用写 JSON）**  
不设置 `LLM_PROVIDERS_JSON` 时，系统会自动按 `config.yaml` 的顺序读取你填了值的通道：
- **Agnes AI（默认首选）**：`AGNES_API_KEY`（默认使用 `https://apihub.agnes-ai.com/v1` 和 `agnes-3.0-flash`，可选 `AGNES_BASE_URL`、`AGNES_MODEL`）
- 自定义中转：`CUSTOM_LLM_BASE_URL`、`CUSTOM_LLM_API_KEY`、`CUSTOM_LLM_MODEL`
- DeepSeek：`DEEPSEEK_API_KEY`
- Gemini：`GEMINI_API_KEY`（可选 `GEMINI_BASE_URL`、`GEMINI_MODEL`）
- OpenAI：`OPENAI_API_KEY`（可选 `OPENAI_BASE_URL`、`OPENAI_MODEL`）
- OpenRouter：`OPENROUTER_API_KEY`（可选 `OPENROUTER_MODEL`）
- 硅基流动：`SILICONFLOW_API_KEY`（可选 `SILICONFLOW_MODEL`）

### 第 4 步：立即手动测试一次
进入仓库顶部 **Actions → Daily GitHub Star Radar → Run workflow**，约 1 分钟后即可在微信收到推送，并刷新你的 GitHub Pages 查看最新卡片看板。之后每天北京时间 **08:30** 会全自动运行。

---

## 二、本地运行与预览

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 复制环境变量模板并按需填写（可选）
copy .env.example .env

# 3. 仅抓取数据并更新网页（不发微信、不调大模型，适合快速验证）
python src/main.py --dry-run --no-llm

# 4. 完整本地运行（调用你配置的模型 + 发微信推送）
python src/main.py

# 5. 启动本地静态 Web UI 预览
python -m http.server -d docs 8080
# 浏览器打开 http://localhost:8080
```

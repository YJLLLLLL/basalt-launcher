# Basalt 网关 · 给不同的人发不同的 API Key

引擎自己只认一个 key，这一层负责把一个引擎拆成多把 key。

```
        ┌──────────────┐   自己的 key      ┌───────────────┐   引擎 key     ┌──────────────┐
张老师 → │              │  sk-basalt-Aa1…  │               │ ─────────────→ │              │
组会   → │  客户端/SDK   │ ───────────────→ │  网关 :8090    │                │  引擎 :8080   │
旧笔记本→ │              │                  │               │ ←───────────── │              │
        └──────────────┘                  └───────────────┘   SSE/JSON      └──────────────┘
                                                 │
                                                 └─ 记账写 keys.json，管理页 :8090/admin（仅本机）
```

## 为什么必须加这一层

引擎（`basalt serve`）的鉴权只有一个值：

- `serve/security.py::key_matches(given, key)` 拿请求头里的 key 和**单个** `shared.api_key` 做一次
  `hmac.compare_digest`，没有 key 列表；
- `serve/config.py:211` 明确报错：`api-key can't be set in a config file`；
- 命令行只有 `--api-key KEY` 和 `--api-key-file FILE`（读首行）。

所以「每人一个 key、各自看用量、能单独停用」在引擎侧做不到，只能放在它前面。

## 启动

```bat
cd D:\Basalt\basalt-launcher

:: 1) 先确认引擎在跑（顺手确认它在你想要的那个模型上）
curl http://127.0.0.1:8080/v1/models -H "Authorization: Bearer 你的引擎key"

:: 2) 起网关（前台跑，先看日志）
python basalt_gateway.py --engine-key 你的引擎key
```

启动后：

- 客户端地址填 `http://<这台机的IP>:8090/v1`
- 管理页开 `http://127.0.0.1:8090/admin`（**只有本机能打开**）
- 第一次进去点「生成 key」，卡片上会显示完整的 `sk-basalt-…`；**关掉就看不见了**（列表只留打码版），忘了复制就停用这条再建一个。

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--host` | `0.0.0.0` | 监听地址；只想本机用就写 `127.0.0.1` |
| `--port` | `8090` | 网关端口（别和引擎的 8080 撞） |
| `--engine` | `http://127.0.0.1:8080` | 引擎地址 |
| `--engine-key` | 环境变量 `BASALT_ENGINE_KEY` | 引擎的 key；引擎没开鉴权时随便填一个，网关会原样转发 |
| `--no-engine-direct` | 关 | 加上后**不允许**客户端直接用引擎 key（默认允许，方便老配置迁移） |

## 每个人的 key 有什么

| 能力 | 说明 |
|---|---|
| 独立 key | `sk-basalt-` 开头，OpenAI / Anthropic / Responses 三种协议都能用 |
| 单独停用 | 停用后立刻 401，不影响别人 |
| 月额度 | 按 token 计（入+出）；超了返回 429 `monthly token quota N reached`。填 0 表示不限 |
| 用量 | 请求数、输入 token、输出 token、最近使用时间与来源 IP |
| 调用流水 | 最近 500 条（时间 / 谁的 / 路径 / 入出 token） |

流式请求（`"stream": true`）边转发边解析 `data:` 行里的 usage，不缓存整段，首字延迟不受影响。

## 出网前必须改的一件事

`D:\Basalt\basalt_config.json` 现在是：

```json
"server": { "host": "0.0.0.0", "port": 8080 }
```

`0.0.0.0` 意味着**局域网内谁都能直接敲 8080**，拿到那一个引擎 key 就等于拿到全部权限，网关被绕过。
分发之前建议二选一：

1. 引擎收回本机：`"host": "127.0.0.1"`，只让网关（同机）访问它 —— **推荐**；
2. 引擎继续开但换一个没人知道的强 key，并且明确「引擎 key 只放网关里，不外发」。

改完重启引擎生效。

## 装成开机自启（可选）

Windows 计划任务，用最高权限、开机触发，动作填：

```
程序：  C:\Users\YJL\AppData\Local\Programs\Python\Python312\python.exe
参数：  D:\Basalt\basalt-launcher\basalt_gateway.py --engine-key <引擎key>
起始于：D:\Basalt\basalt-launcher
```

注意网关依赖引擎：引擎没起来时网关照常监听，但转发会返回 502 `engine unreachable`，不会崩。

## 文件

| 文件 | 内容 | 是否入库 |
|---|---|---|
| `basalt_gateway.py` | 网关本体，仅标准库 | 是 |
| `keys.json` | key 账本 + 用量 + 调用流水（**含明文 key**） | 否（已 gitignore） |
| `usage.json` | 预留，当前用量写在 keys.json 里 | 否 |

# 布料色卡色号对照库（fabric-color-db）

## 数据库格式
- **格式**：单文件 **SQLite 3** 关系型数据库（`fabric_colors.db`，约 1.1 MB）
- **核心表结构**：
  - `color_cards`：色卡主表（`supplier` 供应商、`fabric_name` 款号+布料名、`supplier_card_name` 供应商色卡名、`notes` 规格/成分/米数/特殊色等备注）
  - `color_mappings`：色号对照表（`card_id`、`my_code` 自家色号、`supplier_code` 供应商色号、`color_name` 颜色名称、`notes` 单色备注如加价、`sort_order`）
- **零外部依赖**：仅依赖 Python 3 标准库，无需安装任何第三方包。

## 目录文件说明
| 文件 | 作用 | 是否必发 |
|---|---|---|
| `fabric_colors.db` | 核心数据库文件（所有色卡和色号数据都在这里） | **必发** |
| `db.py` | 数据库读写模块 + 命令行查询/批量转换工具 | **必发** |
| `server.py` | 本地 Web 服务（默认 `http://127.0.0.1:8765`） | 需网页查询/编辑时发 |
| `index.html` | 网页前端界面 | 需网页查询/编辑时发 |
| `启动色号库.bat` | Windows 双击一键启动网页版 | 需网页查询/编辑时发 |

> **最省事的做法**：直接把整个 `fabric-color-db` 文件夹打包发给另一个 AG / 另一台电脑即可开箱即用。

## 常用方式
- **双击启动网页版**：运行 `启动色号库.bat`（自动打开浏览器）
- **命令行查询**：
  ```bash
  python db.py cards
  python db.py query C1806
  python db.py convert --card 195 "1, 5, 12"
  ```
- **发给其他 AG 维护时的提示词建议**：
  > 「继续维护我的布料色卡数据库，路径：`<你的文件夹路径>`。录入色卡时核对照片与色号串，有遮挡看不清不要猜先问我，有重号/缺号提醒我。」

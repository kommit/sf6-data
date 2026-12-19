# Street Fighter 6 Battle Data Extractor & Hitbox Viewer

静态解包《街头霸王 6》（RE Engine）本地 `.pak` 资源包，解析角色 `.fchar.18` 战斗数据，导出：
- **帧数表**（发生/持续/收招/总帧、伤害、命中/被防有利帧、上中下段、卡肉、起始修正、斗气/SA 增减）
- **判定框数据**（攻击框、受击框、被投框、推挤框、近身防框、特殊框，已合并 `esf000` 公共默认框）
- **位移曲线**（`PlaceKey` 逐帧累计位移与瞬时速度）
- **可视化判定框播放器**（HTML5 Canvas，支持 60fps 逐帧播放、SF6 风格帧数条、图层开关、缩放平移、叠加移动轨迹与位移曲线图）

## 环境要求

- Python 3.9+
- 依赖库：`zstandard`（`pip install zstandard`）
- 本地已安装的《街头霸王 6》PC 版

## 使用方法

1. 配置本地游戏路径：

```bash
cp .env.example .env
# 编辑 .env，将 SF6_GAME_DIR 设置为你的 Street Fighter 6 安装目录
```

2. 提取角色 `.fchar.18` 文件并导出全部数据：

```bash
python3 extract_fchar.py
python3 export_frame_data.py
python3 export_hitboxes.py
python3 export_displacement.py
```

3. 启动本地 HTTP 服务并打开判定框播放器：

```bash
python3 -m http.server 8765
# 浏览器访问 http://127.0.0.1:8765/viewer/
```

## 目录结构

- `config.py`：路径管理与 `.env` 加载器
- `pak_reader.py`：RE Engine PAK v4.0 解包器（支持 zlib/zstd 与多包优先级覆盖）
- `rsz_parser.py`：RSZ v16 二进制反序列化器
- `extract_fchar.py`：从本地 `.pak` 提取全角色 `.fchar.18`
- `export_frame_data.py`：导出帧数表（CSV / JSON）
- `export_hitboxes.py`：导出判定框数据（CSV / JSON）
- `export_displacement.py`：导出位移曲线（CSV / JSON）并生成 `viewer/manifest.json`
- `viewer/index.html`：交互式判定框与位移播放器
- `data/rsz_sf6_fchar.json`：`.fchar.18` 所需的精简 RSZ 类型定义
- `data/SF6_fchar.btx`：动作 ID 到招式名称的枚举映射

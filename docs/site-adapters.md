# 多站点接入调研与配置说明

> 状态：**调研 + 配置骨架已就绪，抓取实现未启用**。所有适配器默认 `enabled: false`。
> 本文只描述公开可查的技术结构；不包含任何账号、Cookie 或下载内容。
> 使用前请自行确认目标站点条款、版权与当地法律；本项目仅做本地个人整理。

## 1. 结论速览

| 站点 | 类型 | 推荐后端 | 认证 | 现成支持 | 接入难度 |
|---|---|---|---|---|---|
| nhentai.net | 画廊 | gallery-dl (`nhentai`) | Cloudflare cookie / 可选 API key | gallery-dl 原生 | 低 |
| hitomi.la | 画廊 | gallery-dl (`hitomi`) | 无 | gallery-dl 原生 | 低 |
| 18comic.vip | 画廊 | `jmcomic` 库 | 可选登录 | 无 gallery-dl；有独立库 | 中（图片反混淆） |
| wnacg.com | 画廊 | 自定义 HTML | 无需登录 | 无 gallery-dl；有独立下载器 | 中 |
| panda.chaika.moe | 元数据桥 | metadata（委托下载） | 无 | 无 | 低（仅搜索/映射） |

## 2. 各站点技术结构

### nhentai.net
- 搜索/详情走逆向 API：`/api/galleries/search?query=&page=`、`/api/galleries/{id}`；新版 `/api/v2/…` 支持可选 `Authorization: Key <key>`（[nhentaipy](https://pypi.org/project/nhentaipy-v2/)、[nhviewer API 文档](https://deepwiki.com/ttdyce/nhviewer-universal/3.1-nhentai.net-api)）。
- HTML 受 Cloudflare 保护，需浏览器 `cf_clearance` cookie，约 30 分钟不活动过期（[@rexxhayanasi/nhentai](https://www.npmjs.com/package/@rexxhayanasi/nhentai)）。
- gallery-dl 有 `nhentai` extractor，配置项 `extractor.nhentai.api-key`（[gallery-dl.conf](https://codeberg.org/mikf/gallery-dl/src/branch/master/docs/gallery-dl.conf)）。
- 限速参考：站点主机约 ≤5 req/s，图片 CDN 不限（[Reikai commit](https://github.com/unseensnick/Reikai/commit/c6b23a8d14e48dd10a793e61f1587feb066125b6)）。本配置保守取 2 rps。

### hitomi.la
- 无公开 API。列表/标签为二进制 `index-{lang}.nozomi`、`tag/{ns}:{tag}-{lang}.nozomi`（Range 读 big-endian int32 ID）；详情 `galleries/{id}.js`；搜索复刻站内 `search.js`（B+ 树 + sha256(term)）；图片 URL 由 `gg.js` 算法拼出（[breeze-plugin-hitomi](https://www.jsdelivr.com/package/npm/breeze-plugin-hitomi)、[hitomi-downloader](https://raw.githubusercontent.com/lanyeeee/hitomi-downloader/main/src-tauri/src/hitomi/search.rs)）。
- gallery-dl 有 `hitomi` extractor，`extractor.hitomi.format` = webp/avif；亦可用 `extractor.exhentai.source="hitomi"`（[gallery-dl.conf manpage](https://manpages.debian.org/bookworm-backports/gallery-dl/gallery-dl.conf.5.en.html)）。
- 结论：**不要自写索引解析**，直接复用 gallery-dl。

### 18comic.vip（禁漫天堂 / JMComic）
- gallery-dl 无原生 extractor；社区标准是 [JMComic-Crawler-Python](https://github.com/hect0x7/jmcomic-crawler-python)（`pip install jmcomic`）。
- 推荐 `client_impl=api`（APP 端接口，不限 IP 地区）；API 域名会轮换，需动态更新。
- 图片为**切片反混淆**（scramble），下载后必须还原，否则图是碎的（[nonebot-plugin-jmcomic-pdf](https://pypi.org/project/nonebot-plugin-jmcomic-pdf/)）。
- 搜索/分页/车号直下均被该库封装；登录仅收藏夹需要。

### wnacg.com（绅士漫画）
- 列表 HTML：`/albums.html`、`/albums-index-cate-{cid}.html`、tag 页；卡片选择器 `.gallary_item`，aid 正则 `/photos-index-aid-(\d+)\.html`（[RSSHub wnacg 路由](https://errors.standardbeagle.com/DIYgod/RSSHub/error-c910be)）。
- 下载页 `/download-index-aid-{id}.html`，`a.down_btn` 指向 zip 包（[wnacg.py 示例](https://drive.google.com/file/d/1skTtteSF0osl4PRB8linKSvV9pIRaX4s/view)）。
- 无需登录即可搜索/下载；已有独立 Tauri 下载器 [wnacg-downloader](https://github.com/lanyeeee/wnacg-downloader) 可参考。
- gallery-dl 支持情况未确认 → 归为 `html` 自定义后端，待实现。

### panda.chaika.moe
- **元数据/归档索引**，不是图床。URL `/gallery/{id}/`、`/archive/{id}/`；搜索 `/search/?title=…&tags=…`（[LANraragi Chaika 插件](https://github.com/Difegue/LANraragi/commit/02ea39b8a4850d6715d3399516f3063004325f78)）。
- 用途：把标题/标签映射到 E-Hentai/ExHentai 画廊或归档包，**下载委托**给现有 EH/archiver 适配器。
- 归为 `metadata` 后端，只做搜索/映射，不直接下图。

## 3. 配置方式

`config.yaml` 增加 `sites:` 段（示例见 `config.example.yaml`）。每站点可设：

```yaml
sites:
  nhentai:
    enabled: true            # 默认 false，显式开启
    rate_limit_rps: 2.0
    options:
      api_key: "${EH_NHENTAI_API_KEY:-}"
      cf_clearance: ""       # 从浏览器复制，勿提交
```

代码入口：`eh_pipeline/sites.py`
- `SITES`：内置注册表（URL 模板、认证、后端、限速、备注）。
- `load_sites(cfg)`：合并用户覆盖。
- `enabled_sites(cfg)` / `gallery_dl_sites(cfg)`：筛选。
- CLI：`python -m eh_pipeline sites` 列出注册表与启用状态（不联网）。

## 4. 实施路线（建议顺序）

1. **nhentai / hitomi**：复用现有 `GalleryDL` wrapper，把 `site.url_for(gid)` 传进去即可下载；搜索用各自 API/index（hitomi 搜索可先只支持按 ID）。
2. **chaika**：实现搜索→返回 EH gid/token 映射，接现有 EH 流程。
3. **wnacg**：实现 HTML 列表解析 + zip 包下载（`html` 后端）。
4. **18comic**：引入 `jmcomic` 依赖（可选 extra），实现反混淆还原后接现有打包流程。

## 5. 风险与未验证项

- 所有抓取实现**未编写/未联网验证**；本文结构来自公开资料，站点改版会失效。
- Cloudflare / 反爬 / 域名轮换可能导致 403/空结果；需 cookie 或代理。
- 18comic 图片反混淆若不做，产出为碎图；务必在打包前还原。
- 限速必须遵守，避免 IP 封禁；默认值偏保守。
- 版权/ToS：多数站点内容为转载/扫描，仅建议个人本地整理，勿再分发。

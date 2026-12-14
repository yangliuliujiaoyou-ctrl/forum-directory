# Forum Directory · 轻量论坛静态帖子目录生成器

把已核验的公开帖子元数据整理成分类目录、作者页和按月历史归档，并生成 XML 网站地图。使用 Python 标准库，生成过程离线完成，访客读取静态 HTML。

[新澳门论坛用户名与公开帖子目录](AUTHORS.md) · [使用说明](USAGE.md) · [输入格式](FORMAT.md) · [English overview](README.en.md)

## 适合解决的问题

- 论坛帖子逐期增加，需要一个能持续查阅的公开目录。
- 首页只展示近期内容，希望历史帖子仍有稳定的浏览路径。
- 按作者和月份分页，保留公开主题原链接，不复制论坛正文。
- 生成时核验每篇帖子在历史页中的覆盖，拒绝重复 ID、非公开条目和不安全路径。

## 快速运行

需要 Python 3.9+，Linux 或 macOS。使用 `fcntl` 文件锁，目前不支持原生 Windows。无需安装第三方包。

```sh
python3 -B forum_directory.py build --input example-public-topics.json --output dist --model-json
python3 -B forum_directory.py verify --generation dist/current
python3 -B -m unittest -v test_forum_directory.py
```

示例中的人物、帖子和域名均为合成数据。`--model-json` 只用于演示或显式导入；实际发布应使用单独的公开元数据 SQLite 导出，不能把业务数据库传给本工具。

## 工作方式

```mermaid
flowchart LR
  A[单独导出的公开元数据] --> B[离线校验与生成]
  B --> C[目录与作者历史页]
  B --> D[网站地图与覆盖审计]
  C --> E[核验后原子发布]
  D --> E
  E --> F[访客读取静态页面]
```

生成器不请求网络，不连接业务数据库，不运行聊天或消息提醒。仅 `current/masters/` 可以作为公开静态目录；状态数据库、审计文件、旧版本目录不能对外开放。具体部署边界见 [使用说明](USAGE.md)。

## 实际公开目录

[新澳门论坛用户名目录](AUTHORS.md)是日期明确的公开元数据快照。每个用户名链接到对应作者的最新公开帖子，用户可在原帖继续查看历史记录。它用于展示分类、作者分页和原帖链接的组织方式，不包含帖子正文或私密账号数据。

## 项目来源

本项目整理自 49交友社区（49论坛、澳门论坛、49开奖）的公开帖子目录实践，是可独立运行的通用工具，不是论坛完整程序或线上部署配置。

[访问 49交友社区](https://49jiaoyou.com/?utm_source=github_static_directory&utm_medium=referral&utm_campaign=static_forum_directory)

该链接带有项目来源标记，用于区分从 GitHub 来到社区的访问。项目运行时没有植入统计脚本，生成页面也不依赖外部统计服务。

生成网站地图有助于搜索引擎发现页面，不保证必应收录、排名或访问量。请保留准确标题和公开权限，并维护失效链接。

## 许可

工具源码与文档采用 [MIT License](LICENSE)。公开作者目录仅包含原站公开事实性元数据；原站帖子正文及用户上传内容不包含在本项目的许可中。

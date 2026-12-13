# 公开元数据格式

SQLite 的完整列定义见 `schema.sql`。JSON 演示结构见 `example-public-topics.json`；它也有明确的 schema 和范围声明，不能传入任意业务导出。

| 元信息 | 含义 |
| --- | --- |
| schema_version | 固定为 1 |
| scope | 固定为 all_public_topics |
| canonical_origin | 原站唯一 HTTPS 域名，无路径、账号或查询参数 |
| snapshot_at | 有时区的真实快照时间，转为 UTC |
| source_revision | 不含秘密的导出版本号 |

| 帖子字段 | 含义 |
| --- | --- |
| tid | 正整数，帖子唯一编号，不可重复 |
| author_id | 非负整数，公开作者编号；0 表示访客 |
| nickname | 公开显示名，不使用私密登录 ID |
| cid / category_name / channel | 分类编号、显示名及约定的分类组 |
| title / issue | 原帖公开标题及可选期号 |
| published_at / updated_at | 原始发布和更新时间；不晚于快照时间 |
| canonical_path | 该帖子原路径，必须为 /topic/TID 或 /topic/TID/slug |
| public / http_status | 导出方已核验匿名可见且 HTTP 200 的声明 |

`removed_topics` 只允许帖子 ID 与实际撤下时间；不能携带私密标题或正文。输入中出现重复 ID、错误类型、未来时间、跨站原帖 URL、危险路径或与分类不匹配的数据，会拒绝生成。

作者目录里的公开显示名可能相同，应按公开作者编号归组。工具不推断真实身份、登录凭据、中奖情况或内容可信度。

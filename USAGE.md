# 安装、生成与发布

## 1. 准备输入

使用 Python 3.9+，Linux 或 macOS，保持工具和 `schema.sql` 在同一目录。无需 pip、Node.js、容器或外部网络。

实际输入必须是单独的公开导出：只包含已经确认匿名可见、原帖 HTTP 状态为 200 的帖子元数据。导出程序应自行检查分类权限、删帖、用户删除和改名。字段中的 `public` 与 `http_status` 是导出方的声明，本工具不访问原站核验它们。原站状态变化后，必须重新导出并及时撤下过期内容。

不要复制业务数据库、账号表或聊天数据。专用 SQLite 只能含 `metadata`、`public_topics`、`removed_topics` 三张表，列顺序必须与 `schema.sql` 一致。

## 2. 离线演示

```sh
python3 -B forum_directory.py build --input example-public-topics.json --output dist --model-json
python3 -B forum_directory.py verify --generation dist/current
```

演示 JSON 只能经显式 `--model-json` 使用，示例数据不代表实际网站。真实输入示例：

```sh
python3 -B forum_directory.py build --input /private/public-export.sqlite --output /private/directory-output --stage-only
```

`--stage-only` 先生成并校验一个不可公开的版本，不改 `current`。发布前必须重新核对原站公开权限和输入版本；调用方需要自己的权限屏障，不能用本工具代替实时权限判断。

## 3. 原子发布与静态服务

核验生成结果后，用返回的 `generation` 和 `previous_generation` 执行：

```sh
python3 -B forum_directory.py activate --output /private/directory-output --generation-id GENERATION_ID --expected-current PREVIOUS_GENERATION_ID
```

第一次发布时省略 `--expected-current`。如果当前版本在生成后发生变化，发布会拒绝执行，避免覆盖其他发布者。

仅把 `directory-output/current/masters/` 映射为网站 `/masters/`。不要把输出根目录开放为网站根目录，也不要用对整个输出树的临时 HTTP 服务代替这条边界。输出根目录包含状态 SQLite、审计记录和旧版本，它们不是公开资源。给静态目录关闭文件列表，并确保公开路径不能访问父目录。

## 4. 输出与增量

- `masters/`：目录、分类、作者和按月历史 HTML、CSS 与网站地图。
- `manifest.json`：所有生成文件的 SHA256、版本和输入快照信息。
- `coverage-report.json`：每个公开帖子到历史页的覆盖审计，属于私有管理资料。
- `state.sqlite`、`build-audit.json`：生成器状态与审计，属于私有管理资料。

同一输出目录连续构建时，未变化的作者和月份页面会复用。改页面模板时要更新 `VERSION`，让旧页面重新生成。生成器不自带定时器；如需自动更新，应在后台离线任务中调用，避免让访客等待生成。

默认分类映射：分类 ID 1 为 `channel-a`，2 为 `channel-b`，其他为 `other`。要适配其他分类，需同时修改 `CHANNELS`、输入校验与 `schema.sql`，不能只改显示名称。

## 5. 退回

```sh
python3 -B forum_directory.py rollback --output /private/directory-output
```

如果退回会恢复已经撤下的帖子或变更过的公开元数据，工具会拒绝。此时应使用最新公开导出重新生成，不应手动把 `current` 指回过期目录。生产环境发布前请自行验证权限控制、磁盘空间和回退流程。

## 6. 运行测试

```sh
python3 -B -m unittest -v test_forum_directory.py
```

测试使用临时目录及合成数据，不连接线上论坛。测试通过不等于实体设备测试、完整业务恢复或大规模并发压测。

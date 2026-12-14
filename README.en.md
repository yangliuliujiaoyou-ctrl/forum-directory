# Forum Directory

A standard-library Python tool that builds static forum directories from a dedicated export of public metadata: categories, authors, monthly archives, pagination, XML sitemaps, immutable generations, checksums and topic-coverage audits.

- Python 3.9+, Linux/macOS. No third-party packages. `fcntl` is required.
- No network requests, business-database access or visitor-side polling in the generator.
- Read [the Chinese guide](USAGE.md) and [input schema](FORMAT.md) before publishing real data.

```sh
python3 -B forum_directory.py build --input example-public-topics.json --output dist --model-json
python3 -B forum_directory.py verify --generation dist/current
python3 -B -m unittest -v test_forum_directory.py
```

Only expose `current/masters/` as the static `/masters/` location. Never expose the output root, audit files, build database or old generations. The exporter must verify anonymous publication permissions; this tool cannot establish permissions or HTTP status independently.

[Public author directory example](AUTHORS.md): date-labelled public metadata, names linked to original public posts; no private accounts or message contents.

Project background: [49jiaoyou community（49交友、49论坛、澳门论坛、49开奖）](https://49jiaoyou.com/?utm_source=github_static_directory&utm_medium=referral&utm_campaign=static_forum_directory). This optional link carries a referral label; the tool and generated pages contain no remote analytics code. Sitemaps do not guarantee indexing or ranking.

Source code and project documentation: [MIT](LICENSE). Original forum content and user uploads are not licensed by this repository.

# Security Policy / 安全政策

> This is a private development preview with no public release or security portal yet.
> 当前为内部开发预览，暂未公开发布，亦未设立公开安全受理渠道。

## Confidential Disclosure / 保密漏洞披露

- Do not publicly disclose suspected vulnerabilities, exploit details, or unpatched issues.
- No public email, tracker, or bug-bounty channel is designated here; share reports confidentially only through an authorized private channel with the repository custodian.
- 请勿公开披露疑似漏洞、利用细节或未修复问题。
- 本文件不虚构或指定公开邮箱、追踪系统或赏金渠道；仅通过既有的受权私密渠道向仓库保管方保密报告。

## Redaction & Offline Reproduction / 脱敏与离线复现

- Redact all sensitive data before sharing: omit bearer tokens, `config.json`, `queue.db`, `adapter-recovery.json`, `.torrent` bytes or hashes, usernames, hostnames, volume UUIDs, and real filesystem paths.
- Provide minimal offline reproduction steps using synthetic inputs without live Thunder, external networks, or real user data.
- 报告前务必彻底脱敏：移除 Bearer 令牌、`config.json`、`queue.db`、`adapter-recovery.json`、种子内容或哈希、用户名、主机名、卷 UUID 与真实路径。
- 优先提供基于合成数据的最小离线复现步骤，勿依赖真实迅雷、外部网络或真实用户数据。

## Scope Notes / 安全边界说明

- `serve` and `service start` bind `127.0.0.1` with dispatch off by default and require bearer tokens on non-health routes. Keep state and backups private (`0700` / `0600`) outside download roots. Snapshots contain credentials and request data; checksums are not encryption or authentication. Review `service pending` locally, never in public logs.
- 前后台服务仅监听 `127.0.0.1`，默认关闭派发，除健康检查外均需 Bearer 令牌。状态与备份（`0700`/`0600`）放在下载根目录之外。快照含凭据和请求数据，校验和不提供加密或身份认证。积压详情只在本机核对。

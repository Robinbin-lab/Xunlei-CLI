"""Chinese text rendering and interactive root prompt for thunderctl --zh."""
from __future__ import annotations

import re
import sys
import unicodedata

_SECRET_KEYS = ('token', 'secret', 'password', 'passwd', 'authorization', 'cookie',
                'credential', 'passkey', 'api_key', 'apikey', 'access_key', 'private_key', 'bearer', 'torrent_base64')
_REDACT_RULES = (
    (re.compile(r'([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s@]+:[^/\s@]+@'), r'\1[已隐藏]@'),
    (re.compile(r'(?i)\b(authorization)\s*[:=]\s*(?:(?:bearer|basic)\s+)?[^\s,;\'"&]+'), r'\1=[已隐藏]'),
    (re.compile(r'(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+'), r'\1 [已隐藏]'),
    (re.compile(r'(?i)\b(token|password|passwd|secret|passkey|cookie|api[_-]?key|access_key)\s*[:=]\s*[^\s,;\'"&]+'), r'\1=[已隐藏]'),
)
_FIELDS = {
    'pending': '待核对请求',
    'running': '服务运行中', 'managed': '允许后台管理', 'same_installation': '安装位置匹配', 'same_port': '端口匹配',
    'root_count': '下载根目录数', 'login': '登录启动配置', 'queue_counts': '本地回执计数', 'recovery_pending': '存在待恢复记录',
    'links_enabled': '允许直链派发', 'queued': '排队', 'unknown': '结果不明', 'failed': '失败', 'confirmed': '已确认',
    'queued_links': '其中排队的直链', 'bytes': '备份字节数', 'total_size': '总大小（字节）',
    'simulation': '离线模拟', 'states': '状态变化', 'simulated_tasks': '模拟任务数',
    'required_version': '要求的迅雷版本', 'required_build': '要求的构建号', 'blockers': '未通过项',
    'port': '端口', 'roots': '下载根目录', 'path': '路径', 'volume_uuid': '卷 UUID', 'mount_path': '挂载点', 'roots_ready': '根目录就绪',
    'supported_version': '迅雷版本受支持', 'session_ready': '会话就绪', 'no_legacy_agent': '无冲突代理', 'service_online': '本地服务在线',
    'no_recovery_log': '无待恢复记录', 'dispatch_enabled': '允许派发', 'event': '事件', 'request_id': '请求 ID', 'task_id': '任务 ID',
    'state': '状态', 'status': '任务状态', 'error': '错误', 'reason': '原因', 'recovery': '恢复状态', 'directory': '目标目录',
    'save_path': '保存路径', 'root': '根目录', 'volume': '卷信息', 'name': '名称', 'info_hash': 'InfoHash', 'total_bytes': '总大小（字节）',
    'size_bytes': '大小（字节）', 'length': '总大小（字节）', 'budget_bytes': '预估占用（字节）', 'available_bytes': '可用空间（字节）',
    'reserve_bytes': '预留空间（字节）', 'file_count': '文件数', 'files': '文件列表', 'piece_length': '分片大小（字节）', 'private': '私有种子',
    'reused': '复用请求', 'deduplicated': '幂等复用', 'kind': '类型', 'progress': '进度', 'speed': '速度', 'version': '版本',
    'mode': '模式', 'demo': '离线演练', 'idempotency_key': '幂等键',
}
_STATES = {
    'installed': '已设置（仅收单）', 'not_installed': '未设置', 'unavailable': '此配置不可用',
    'queued': '排队中', 'confirmed': '已确认', 'failed': '已失败', 'unknown': '状态不明', 'pending': '待处理',
    'downloading': '下载中', 'paused': '已暂停', 'completed': '已完成', 'listening': '监听中',
    'none': '无待恢复项', 'clean': '无待恢复项', 'restored': '已恢复', 'applied': '已恢复', 'conflict': '存在冲突',
}
_HINTS = {
    'Verify the snapshot. Choose a new non-default state directory and another port.': '请核验备份，指定全新的非默认状态目录，另选一个空闲端口。',
    'Check service status. Stop the matching server and wait for maintenance to finish.': '请用 service status 核对状态，先停对应服务并等待维护结束。',
    'Use the installed executable from a trusted prefix; check its install manifest.': '请使用已安装的命令，并核实安装清单。',
    'Review the existing login file privately. It was not replaced or removed.': '现有登录项与当前安装不符，未修改。请在本机核对来源。',
    'Stop a foreground server in its terminal or use the matching installed executable.': '请在原终端停前台服务，或用相同安装位置的命令停后台服务。',
    'Check the port, config --check and service status. Use compat before real dispatch.': '请检查端口，运行 config --check 和 service status。真实派发前先运行 compat。',
    'Check service status. A worker may still start; do not retry or submit.': '启动结果未确认，服务仍可能启动。用 service status 核对，勿重复启动或提交。',
    'Stopping after the current operation. Check service status before making changes.': '正在等待当前操作结束；请用 service status 核实停服后再变更。',
    'Stop and review recovery and unknown receipts before enabling delivery.': '开启派发前先停服，核查待恢复记录和未确认回执。',
    'Queued links require a separate review. Never enable links automatically.': '队列中有直链，须单独复核授权，不要自动开启直链派发。',
    'Review all queued receipts before explicitly accepting the backlog for this start.': '本次启动前须逐项复核积压请求，仅在全部获准后显式接受。',
    'Choose an unused loopback port while stopped. Do not stop an unrelated service.': '请停服后改用空闲端口，不要停止其他程序。',
    'Check service status, installation, state and port. No credentials sent. Do not resubmit.': '请用 service status 核对安装位置、状态目录与端口。本次未发送凭据，不要重复提交。',
    'Check private paths and integrity. Creating a backup requires a stopped service and a new directory.': '请核对备份路径、私密权限和完整性。创建备份须先停服，目标必须是新目录。',
    'Check thunderctl --help or thunderctl COMMAND --help.': '参数无效：请运行 thunderctl --help 或 thunderctl <命令> --help 核对用法。',
    'Check input, dedicated directory, capacity and prior receipts.': '请求被拒：请核对输入参数、专用空目录、磁盘剩余容量及历史回执。',
    'Check the state and service pairing. Never share the token.': '鉴权失败：请确认 --state 与运行中服务匹配，切勿泄露或共享令牌。',
    'Check request ID versus numeric task ID.': '未找到记录：请核对 32 位请求 ID 与数字任务 ID 是否混淆。',
    'Adapter unavailable. Do not enable dispatch to troubleshoot.': '适配器不可用：请运行 thunderctl doctor 排查，切勿为排障开启 --enable-dispatch。',
    'Check the receipt before retrying.': '请先用 thunderctl request 或 lookup 核对回执，再决定是否重试。',
    'Check the original mount, permissions and native helpers.': '请检查原挂载点、目录读写权限及原生辅助工具，勿重建缺失挂载目录。',
    'Requires Thunder 5.80.8 (66675).': '需安装受支持的迅雷 5.80.8 (66675)。',
    'Check the unlocked console, running app and runtime helper.': '请检查已解锁桌面会话、迅雷是否运行及原生运行时辅助工具。',
    'Do not run competing controllers.': '检测到旧控制器，请勿并行派发或擅自停用日用服务。',
    'Check the configured port and foreground service.': '请检查配置端口、前台 thunderctl serve 或后台 service status。',
    'Stop and review recovery before dispatch.': '请先停止派发，运行 thunderctl recover 检查并处理待恢复设置。',
    'Stop. Never resend automatically.': '请立即停止，切勿自动重发；先用 thunderctl request 或 reconcile 核实状态。',
    'Check the original receipt. No match does not prove non-delivery. Do not resend.': '请核对原始回执；未查到匹配不能证明未送达，切勿直接重发。',
    'Still unconfirmed. Keep the request ID; do not resend.': '仍未确认：请保留当前请求 ID，稍后用 thunderctl wait 或 request 查询，切勿重发。',
    'Check permissions, native helpers and configuration with thunderctl doctor.': '请运行 thunderctl doctor 检查权限、原生辅助工具及本地配置。',
    'Check --state and private permissions. For new state use init --root PATH.': '请检查 --state 路径及仅限当前用户的私密权限；首次初始化请用 thunderctl init --root <已有绝对目录>。',
    'Choose an existing absolute directory on a writable mounted volume, without symlinks.': '请选择已挂载可写卷上已存在的绝对目录，且路径中不含符号链接或 ..。',
    'Use a valid BitTorrent v1 file up to 1 MiB.': '请提供有效的 BitTorrent v1 种子文件（不超过 1 MiB）。',
    'Check native helpers: run make build from source or reinstall.': '未找到原生辅助工具：请从源码运行 make build 或重新安装。',
    'Check service and receipt. Never resend automatically or change the key.': '请检查服务并用原幂等键运行 thunderctl lookup 核对回执，切勿自动重发或更换 --key。',
    'Check the configured port and foreground service with thunderctl doctor.': '无法连接本地服务：请运行 thunderctl doctor 检查端口与服务。',
}
_DOCTOR_KEYS = {
    'roots_ready': 'Check the original mount, permissions and native helpers.', 'supported_version': 'Requires Thunder 5.80.8 (66675).',
    'session_ready': 'Check the unlocked console, running app and runtime helper.', 'no_legacy_agent': 'Do not run competing controllers.',
    'service_online': 'Check the configured port and foreground service.', 'no_recovery_log': 'Stop and review recovery before dispatch.',
}
_ERRORS = {
    'root_in_use': ('目录仍被历史回执引用', '保留此根目录，不要删除回执。'),
    'last_root': ('不能移除最后一个根目录', '请先添加其他根目录。'),
    'root_not_found': ('未配置此根目录', '请核对 config 显示的绝对路径。'),
    'download roots must not overlap': ('根目录重复或嵌套', '请分别使用不重叠的目录。'),
    'state and download roots must not overlap': ('状态与下载根目录重叠', '请分别使用不重叠的目录。'),
    'invalid_arguments': ('参数无效', 'Check thunderctl --help or thunderctl COMMAND --help.'),
    'service_unreachable': ('本地服务不可达', 'Check the configured port and foreground service with thunderctl doctor.'),
    'invalid_root': ('下载根目录无效', 'Choose an existing absolute directory on a writable mounted volume, without symlinks.'),
    'invalid_request_id': ('请求 ID 无效', '请核对 32 位小写十六进制请求 ID。'), 'invalid_receipt': ('回执格式异常', 'Check the receipt before retrying.'),
    'not_found': ('未找到记录', 'Check request ID versus numeric task ID.'), 'unauthorized': ('鉴权失败', 'Check the state and service pairing. Never share the token.'),
    'lookup_failed': ('查询失败', 'Check the original receipt. No match does not prove non-delivery. Do not resend.'),
    'wait_timeout': ('等待超时', 'Still unconfirmed. Keep the request ID; do not resend.'), 'interrupted': ('操作已中断', 'Check the original receipt. No match does not prove non-delivery. Do not resend.'),
    'failed': ('请求失败', 'Stop. Never resend automatically.'), 'unknown': ('投递状态不明', 'Stop. Never resend automatically.'),
    'operation_failed': ('操作失败', 'Check permissions, native helpers and configuration with thunderctl doctor.'), 'adapter_unavailable': ('适配器不可用', 'Adapter unavailable. Do not enable dispatch to troubleshoot.'),
    'initialization cancelled': ('已取消初始化', '如需初始化，请重新运行 thunderctl init --root <已有绝对目录>。'), 'init requires --root PATH without a terminal': ('非交互环境缺少根目录', '请在命令中显式传入 --root <已有绝对目录>。'),
    'another serve instance is already running for this state': ('服务实例已在运行', '同一 --state 目录仅允许单实例；请先停止现有 serve 再操作。'), '--enable-links requires --enable-dispatch': ('参数组合无效', '启用 --enable-links 前必须同时显式开启 --enable-dispatch。'),
    'adapter requires the account default state and HOME': ('状态目录不符要求', '真实派发与恢复必须使用账户默认 --state 目录且不得改写 HOME。'), 'no queue to reconcile': ('缺少队列文件', '当前 --state 目录无 queue.db，请确认 --state 路径正确。'),
    'insufficient_capacity': ('磁盘可用空间不足', '请清理目标卷空间或更换已配置的下载根目录后再试。'),
}
_RECOVERY_HINTS = {'conflict': '存在恢复冲突：请停止派发并人工核查 adapter-recovery.json，切勿强行覆盖。',
                   'pending': '存在待恢复设置：请先停止 serve，再运行 thunderctl recover --apply 恢复并校验。'}


def _is_secret(key: str) -> bool:
    return any(tok in key.lower().replace('-', '_') for tok in _SECRET_KEYS)


def _clean(text: str) -> str:
    """Redact inline credentials and escape control/BiDi characters."""
    for pattern, repl in _REDACT_RULES:
        text = pattern.sub(repl, text)
    out = []
    for ch in text:
        cp = ord(ch)
        bad = cp < 0x20 or cp == 0x7F or 0x80 <= cp <= 0x9F or unicodedata.category(ch) in ('Cc', 'Cf', 'Zl', 'Zp')
        out.append((f'\\x{cp:02x}' if cp < 0x100 else (f'\\u{cp:04x}' if cp < 0x10000 else f'\\U{cp:08x}')) if bad else ch)
    return ''.join(out)


def _fmt(key: str, value: object) -> str:
    if type(value) is bool:
        return '是 (true)' if value else '否 (false)'
    if value is None or isinstance(value, (int, float)):
        return '未知 (null)' if value is None else str(value)
    if isinstance(value, str):
        safe = _clean(value)
        if key == 'blockers' and value in _FIELDS:
            return f'{_FIELDS[value]} ({safe})'
        if key in ('state', 'states', 'status', 'event', 'recovery', 'login') and value in _STATES:
            return f'{_STATES[value]} ({safe})'
        return f'{_ERRORS[value][0]} ({safe})' if key == 'error' and value in _ERRORS else safe
    if isinstance(value, dict):
        parts = [f'{_FIELDS.get(str(k), _clean(str(k)))}：{_fmt(str(k), v)}' for k, v in value.items() if not _is_secret(str(k))]
        return ' | '.join(parts) if parts else '无'
    return '[' + ', '.join(_fmt(key, x) for x in value) + ']' if isinstance(value, list) else _clean(str(value))


def _collect_hints(payload: dict) -> list[str]:
    raw_items = ([payload['hint']] if isinstance(payload.get('hint'), str) else []) + (payload['hints'] if isinstance(payload.get('hints'), list) else [])
    translated = any(str(x) in _HINTS for x in raw_items)
    hints = [_HINTS[str(x)] if str(x) in _HINTS else _clean(str(x)) for x in raw_items if str(x)]
    if not translated:
        err = payload.get('error')
        if isinstance(err, str) and err in _ERRORS:
            hints.append(_HINTS.get(_ERRORS[err][1], _ERRORS[err][1]))
        hints.extend(_HINTS[key] for check, key in _DOCTOR_KEYS.items() if payload.get(check) is False)
    rec = payload.get('recovery')
    if isinstance(rec, str) and rec in _RECOVERY_HINTS:
        hints.append(_RECOVERY_HINTS[rec])
    if payload.get('state') == 'unknown' and not hints:
        hints.append(_HINTS['Stop. Never resend automatically.'])
    return list(dict.fromkeys(h for h in hints if h))


def render(payload: dict) -> str:
    """Render a CLI payload dictionary into safe Chinese text while preserving machine status."""
    if not isinstance(payload, dict):
        return '结果：失败 (ERROR)'
    ok = payload.get('ok') is True
    if 'roots_ready' in payload:
        lines = ['本地检查：根目录正常 (OK)，派发条件另见下方' if ok else '本地检查：异常 (ERROR)']
    else:
        lines = ['结果：成功 (OK)' if ok else '结果：失败 (ERROR)']
    for raw_k, value in payload.items():
        k = str(raw_k)
        if k in ('ok', 'schema_version', 'hint', 'hints') or _is_secret(k):
            continue
        label = '文件数量' if k == 'files' and type(value) is int else _FIELDS.get(k, _clean(k))
        if isinstance(value, list):
            lines.append(f'{label}：' if value else f'{label}：无')
            lines.extend(f'  - {_fmt(k, item)}' for item in value)
        else:
            lines.append(f'{label}：{_fmt(k, value)}')
    hints = _collect_hints(payload)
    if hints:
        lines.extend([f'建议：{hints[0]}'] if len(hints) == 1 else ['建议：', *(f'  - {h}' for h in hints)])
    return '\n'.join(lines)


def prompt_root() -> str:
    """Prompt on stderr in Chinese for an existing absolute download root; blank cancels."""
    print('请输入已存在的绝对下载根目录（留空取消）：', file=sys.stderr, end='', flush=True)
    line = sys.stdin.readline().rstrip('\r\n')
    return line if line.strip() else ''

# -*- coding: utf-8 -*-
"""
TgtoDrive 插件：115 番号整理（按番号建文件夹）

用途：扫描 115 指定文件夹内的文件，从文件名识别日本有码厂商的番号，
为每个番号创建一个同名文件夹（已存在则复用），再把文件移进去。

示例：
  SSIS-123.mp4            -> SSIS-123/SSIS-123.mp4
  ssis123.mp4             -> SSIS-123/SSIS-123.mp4（番号小写改大写，再移进去）
  [SSIS-123] 标题.mp4     -> SSIS-123/[SSIS-123] 标题.mp4
  MIDE-456-C.mp4          -> MIDE-456/MIDE-456-C.mp4（-C 后缀原样保留）
  ssis-123-ltx.mp4        -> SSIS-123/SSIS-123-LTX.mp4（ltx 也改大写）
  JUL-789.srt（同番号字幕）-> JUL-789/JUL-789.srt

重命名规则（v1.1.0 新增，默认开，可在表单里关掉）：
- 文件名里的番号小写改大写，已是大写的不动：ssis-123 -> SSIS-123，
  ssis123 / ssis_123 也会归一化为 SSIS-123。
- 番号后的 -C 后缀原样保留，不删除、不改大小写：SSIS-123-C 还是 SSIS-123-C，
  ssis-123-c 还是 ssis-123-c。
- 文件名里独立的 ltx（小写）改大写 LTX，如 SSIS-123-ltx -> SSIS-123-LTX，
  ltx-123 -> LTX-123；长单词里的 ltx（如 altx）不动。
- 只改番号和 ltx 这两处，文件名其余部分、扩展名大小写都不动。
  已在同名番号文件夹里的文件不移动，但仍会按上面规则重命名。

识别规则（默认通用模式）：
- 有码番号一般是 2-6 个字母 + 数字，字母与数字之间可带 - / _ / 空格，也可无分隔符。
  带分隔符时数字 2-5 位，无分隔符时数字 3-5 位，归一化为大写 + 连字符，如 SSIS-123。
- 覆盖 S1 / Moodyz / IdeaPocket / Madonna / Attackers 等常见有码厂商，
  不用逐个列厂商白名单；想只认指定厂商时可切到白名单模式并填自定义前缀。
- 默认不认 FC2（FC2-PPV 是无码，数字 5-7 位），也不认 1PONDO / HEYZO /
  CARIB / 东京热等无码格式，以及日期码 041117_510 这类纯数字码。
- 排除压制 / 封装标记：X264、X265、HEVC、H264、AAC、DTS、WEB、HDR、
  BDRIP、REMUX 等前缀不会被当成番号；SIS001、1080P、720P、2160P 会先去掉再匹配。

安全默认值：dry_run 默认开启，只报告不创建文件夹、不移动、不重命名。
先用测试目录跑通、核对日志，再关闭 dry_run 并设定时。

重命名接口（v1.1.0，公开脚本核对）：
  POST https://webapi.115.com/files/edit  表单 fid=<文件 fid> file_name=<新文件名>

本插件直接调用 115 网页接口（webapi.115.com）。默认继承模式下，插件
凭 TgtoDrive 的 OpenAPI 令牌调用 POST /api/115/openapi-cookie，临时
取得宿主当前保存的 115 Cookie，只在本轮内存中使用，不落盘、不进日志；
你只需在「实用工具 → OpenAPI」创建一个令牌填进插件表单。也可切换为
手动模式，直接填 115 Cookie。
注意 TgtoDrive 插件表单的 password 字段只是界面遮蔽，保存值是服务器
上的明文 JSON，请确保 TgtoDrive 本身不暴露公网、db 目录不外泄。
OpenAPI 令牌具有后台管理员权限，只给可信插件使用，可随时撤销。

文件夹创建接口（已用公开脚本核对）：
  POST https://webapi.115.com/files/add  表单 pid=<父目录 cid> cname=<文件夹名>
  成功返回 state=true, cid=<新文件夹 cid>；已存在时 errno=20004，插件会重列目录复用。
移动接口与上一个大文件过滤插件相同：
  POST https://webapi.115.com/files/move 表单 pid=<目标 cid> fid=<文件 fid>
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

PLUGIN_MANIFEST = {
    "schema_version": 1,
    "id": "pan115-av-code-organizer",
    "name": "115 番号整理（按番号建文件夹）",
    "version": "1.1.0",
    "description": "从文件名识别日本有码番号，番号小写改大写，创建同名文件夹并把文件移进去",
    "author": "Muse",
    "timeout": 1800,
    "inputs": [
        {
            "name": "auth_mode",
            "label": "115 凭据来源",
            "type": "select",
            "default": "inherit",
            "options": [
                {"label": "继承 TgtoDrive 已登录的 115 Cookie（推荐）", "value": "inherit"},
                {"label": "手动填写 115 Cookie", "value": "manual"},
            ],
            "help": "继承模式需在「实用工具 → OpenAPI」创建访问令牌填到下面，插件临时取宿主 Cookie，只在内存中使用。",
        },
        {
            "name": "openapi_token",
            "label": "TgtoDrive OpenAPI 令牌（继承模式必填）",
            "type": "password",
            "default": "",
            "help": "在「实用工具 → OpenAPI」创建。令牌有后台管理员权限，只填在自己的 TgtoDrive 里，可随时撤销。",
        },
        {
            "name": "openapi_base_url",
            "label": "TgtoDrive 地址（继承模式）",
            "type": "text",
            "default": "http://127.0.0.1:12366",
            "help": "插件在容器内运行时默认即可；端口改过或反代部署时按实际填写。",
        },
        {
            "name": "cookie",
            "label": "115 Cookie（手动模式必填）",
            "type": "password",
            "default": "",
            "help": "仅手动模式使用：登录 115.com 后浏览器里的 Cookie，需含 UID/CID/SEID。不要发给任何人。",
        },
        {
            "name": "scan_cid",
            "label": "扫描目录 ID（cid）",
            "type": "text",
            "required": True,
            "help": "要整理的文件夹 ID，不能填根目录 0。在 115 网页打开目录，地址栏 cid= 后面就是。",
        },
        {
            "name": "recursive",
            "label": "递归扫描子文件夹",
            "type": "boolean",
            "default": True,
            "help": "开：子文件夹里的文件也会整理，番号文件夹建在文件原来的父目录下；关：只整理扫描目录顶层文件。已在同名番号文件夹内的文件会被跳过，不会再移动。",
        },
        {
            "name": "pattern_mode",
            "label": "番号识别模式",
            "type": "select",
            "default": "general",
            "options": [
                {"label": "通用：2-6 字母 + 数字，覆盖全部有码厂商", "value": "general"},
                {"label": "白名单：只认下方自定义前缀", "value": "whitelist"},
            ],
            "help": "通用模式已覆盖 S1、Moodyz、IdeaPocket、Madonna 等常见厂商；误识别多时切白名单。",
        },
        {
            "name": "custom_prefixes",
            "label": "自定义厂商前缀（逗号分隔）",
            "type": "text",
            "default": "",
            "help": "白名单模式必填，如 SSIS,IPX,JUL,MIDE；通用模式留空即可，也可填 7 字母以上等特殊前缀强制识别。",
        },
        {
            "name": "exclude_prefixes",
            "label": "排除前缀（逗号分隔）",
            "type": "text",
            "default": "X264,X265,HEVC,H264,H265,AVC,AAC,DTS,AC3,HDR,SDR,UHD,WEB,DL,BDRIP,REMUX,FLAC,MP4,MKV,AVI,RMVB,WMV,MOV,FLV,TS,M2TS,JPG,PNG,SRT,ASS",
            "help": "这些前缀即使符合字母+数字也不会被当成番号，压制/封装标记放这里。",
        },
        {
            "name": "include_fc2",
            "label": "也整理 FC2（无码）",
            "type": "boolean",
            "default": False,
            "help": "默认关：FC2-PPV 文件会被跳过并计入无番号。开：FC2-PPV-123456 会归到 FC2-PPV-123456 文件夹。",
        },
        {
            "name": "move_related",
            "label": "同番号关联文件一起移",
            "type": "boolean",
            "default": True,
            "help": "开：字幕、封面、nfo 等关联文件只要文件名里有同一番号，也移进同一番号文件夹；关：只移视频文件。",
        },
        {
            "name": "rename_code",
            "label": "番号小写改大写（重命名）",
            "type": "boolean",
            "default": True,
            "help": "开：把文件名里的番号小写改大写，已是大写的不动；-C 后缀原样保留；独立的 ltx 改大写 LTX。关：只建文件夹移动，不改文件名。",
        },
        {
            "name": "dry_run",
            "label": "演练模式（只报告，不建文件夹、不移动）",
            "type": "boolean",
            "default": True,
            "help": "首次务必开启，核对日志无误后再关闭。",
        },
        {
            "name": "video_exts",
            "label": "视频扩展名（逗号分隔）",
            "type": "text",
            "default": "mkv,mp4,iso,ts,m2ts,avi,mov,wmv,flv,webm,mpg,mpeg,rmvb",
        },
        {
            "name": "related_exts",
            "label": "关联文件扩展名（逗号分隔）",
            "type": "text",
            "default": "srt,ass,ssa,sub,vtt,sup,nfo,jpg,jpeg,png,webp,txt",
        },
        {
            "name": "max_actions",
            "label": "单次最多移动文件数",
            "type": "number",
            "default": 100,
            "min": 1,
            "max": 1000,
            "step": 1,
            "help": "安全上限，防止目录填错时一次动太多文件。",
        },
        {
            "name": "interval_seconds",
            "label": "请求间隔（秒）",
            "type": "number",
            "default": 0.5,
            "min": 0,
            "max": 10,
            "step": 0.1,
        },
        {
            "name": "proxy",
            "label": "代理（可选）",
            "type": "text",
            "default": "",
            "help": "留空为直连 115。需要代理时填 http://host:port。",
        },
    ],
}

API_BASE = "https://webapi.115.com"
MAX_SCAN_ITEMS = 20000
MAX_DEPTH = 20

DEFAULT_EXCLUDE_PREFIXES = {
    "X264", "X265", "HEVC", "H264", "H265", "AVC", "AAC", "DTS", "AC3",
    "HDR", "SDR", "UHD", "WEB", "DL", "BDRIP", "REMUX", "FLAC",
    "MP4", "MKV", "AVI", "RMVB", "WMV", "MOV", "FLV", "TS", "M2TS",
    "JPG", "PNG", "SRT", "ASS",
}

# 番号候选：2-6 字母 + 可选分隔符 + 2-5 数字；无分隔符时数字在后一步要求 3-5 位。
_CODE_RE = re.compile(r"(?<![A-Z])([A-Z]{2,6})([-_ ])?(\d{2,5})(?![0-9])")
_CODE_RE_I = re.compile(r"(?<![A-Z])([A-Z]{2,6})([-_ ])?(\d{2,5})(?![0-9])", re.IGNORECASE)
_FC2_RE = re.compile(r"FC2[-_\s]?PPV[-_\s]?(\d{5,7})|FC2[-_\s]?(\d{5,7})")
_FC2_RE_I = re.compile(r"FC2[-_\s]?PPV[-_\s]?(\d{5,7})|FC2[-_\s]?(\d{5,7})", re.IGNORECASE)
# 独立的 ltx：前后不能是字母或数字，避免改到长单词里的 ltx。
_LTX_RE = re.compile(r"(?<![A-Za-z0-9])ltx(?![A-Za-z0-9])", re.IGNORECASE)
_CODE_FOLDER_RE = re.compile(r"^[A-Z]{2,6}-\d{2,5}$")
_DOMAIN_PREFIX_RE = re.compile(
    r"^[a-z0-9-]+\.(com|net|org|info|xyz|cc|me|tv|io)@", re.IGNORECASE
)


def _item_id(item):
    return str(item.get("fid") or item.get("cid") or "")


def _is_folder(item):
    return not item.get("fid")


def _item_name(item):
    return str(item.get("n") or item.get("name") or item.get("file_name") or "")


def _parse_exts(text):
    exts = set()
    for part in str(text or "").replace("，", ",").split(","):
        ext = part.strip().lower().lstrip(".")
        if ext:
            exts.add(ext)
    return exts


def _parse_prefixes(text):
    prefixes = set()
    for part in str(text or "").replace("，", ",").split(","):
        prefix = part.strip().upper()
        if prefix:
            prefixes.add(prefix)
    return prefixes


def _parse_bool(value, default, name):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y", "on"):
        return True
    if text in ("false", "0", "no", "n", "off", ""):
        return False if text != "" else default
    raise ValueError("参数 %s 无法识别为是/否：%s" % (name, value))


def _file_ext(name):
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1].lower()


def _is_code_folder(name):
    return bool(_CODE_FOLDER_RE.match(str(name or "").strip().upper()))


def extract_code(filename, exclude_prefixes=None, custom_prefixes=None,
                 pattern_mode="general", include_fc2=False):
    """从文件名提取有码番号，归一化为大写 + 连字符，如 SSIS-123；无则返回 None。

    规则见文件头 docstring。custom_prefixes 为显式前缀集合时优先按它们匹配，
    可覆盖 7 字母以上等通用正则够不到的前缀。
    """
    exclude = set(exclude_prefixes) if exclude_prefixes is not None else set(DEFAULT_EXCLUDE_PREFIXES)
    custom = set(custom_prefixes or set())
    raw = str(filename or "").strip()
    if not raw:
        return None
    # 去扩展名，去域名前缀，去 SIS001 / 分辨率标记，避免它们抢匹配。
    stem = raw
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    stem = _DOMAIN_PREFIX_RE.sub("", stem)
    clean = stem.upper()
    clean = clean.replace("SIS001", " ")
    for token in ("1080P", "720P", "2160P", "4K", "8K"):
        clean = clean.replace(token, " ")
    clean = re.sub(r"\s+", " ", clean).strip()

    # FC2：开启时才归一化为 FC2-PPV-123456；默认不认，通用正则里 FC2/PPV 也会被排除。
    fc2_match = _FC2_RE.search(clean)
    if fc2_match and include_fc2:
        number = fc2_match.group(1) or fc2_match.group(2)
        if number:
            return "FC2-PPV-" + number

    # 自定义前缀优先（最长优先，避免 SSIS 被 SIS 抢先）。
    for prefix in sorted(custom, key=len, reverse=True):
        match = re.search(
            r"(?<![A-Z])" + re.escape(prefix) + r"[-_ ]?(\d{2,5})(?![0-9])", clean
        )
        if match:
            if prefix in exclude:
                continue
            return prefix + "-" + match.group(1)
    if pattern_mode == "whitelist":
        return None

    for match in _CODE_RE.finditer(clean):
        letters, sep, digits = match.group(1), match.group(2), match.group(3)
        if letters in exclude:
            continue
        if not sep and len(digits) < 3:
            # 无分隔符时至少 3 位数字，避免 AB12 这类短标记误判。
            continue
        if letters in ("FC2", "PPV"):
            continue
        return letters + "-" + digits
    return None


def _find_code_span(stem, exclude_prefixes=None, custom_prefixes=None,
                    pattern_mode="general", include_fc2=False):
    """在原始文件名 stem 里找第一个番号，返回 (start, end, 归一化番号)，无则返回 None。

    与 extract_code 用同一套判定（排除前缀、白名单、FC2、SIS001），但返回
    原文里的起止位置，供重命名时只替换番号这一段、其余原样保留。
    """
    exclude = set(exclude_prefixes) if exclude_prefixes is not None else set(DEFAULT_EXCLUDE_PREFIXES)
    custom = set(custom_prefixes or set())
    text = str(stem or "")
    if not text:
        return None
    # FC2：开启时才认，返回整个 FC2-PPV-123456 跨度。
    fc2_match = _FC2_RE_I.search(text)
    if fc2_match and include_fc2:
        number = fc2_match.group(1) or fc2_match.group(2)
        if number:
            return (fc2_match.start(), fc2_match.end(), "FC2-PPV-" + number)
    # 自定义前缀优先（最长优先）。
    for prefix in sorted(custom, key=len, reverse=True):
        if prefix in exclude:
            continue
        match = re.search(
            r"(?<![A-Z])" + re.escape(prefix) + r"[-_ ]?(\d{2,5})(?![0-9])",
            text, re.IGNORECASE,
        )
        if match:
            return (match.start(), match.end(), prefix + "-" + match.group(1))
    if pattern_mode == "whitelist":
        return None
    for match in _CODE_RE_I.finditer(text):
        letters, sep, digits = match.group(1).upper(), match.group(2), match.group(3)
        if letters in exclude:
            continue
        if letters + digits == "SIS001":
            # SIS001 是发布站标记，不是番号。
            continue
        if not sep and len(digits) < 3:
            continue
        if letters in ("FC2", "PPV"):
            continue
        return (match.start(), match.end(), letters + "-" + digits)
    return None


def normalize_filename(filename, exclude_prefixes=None, custom_prefixes=None,
                       pattern_mode="general", include_fc2=False):
    """重命名用的新文件名：番号小写改大写，ltx 改大写 LTX，其余原样保留。

    - 番号段替换为归一化形式（大写 + 连字符），如 ssis123 -> SSIS-123。
    - 番号后的 -C / -c 等后缀不在番号段内，原样保留，不删除、不改大小写。
    - 独立的 ltx 改 LTX，长单词里的 ltx 不动。
    - 扩展名大小写不动，无番号时只做 ltx 这一项。
    """
    raw = str(filename or "")
    if not raw:
        return raw
    if "." in raw:
        stem, ext = raw.rsplit(".", 1)
        suffix = "." + ext
    else:
        stem, suffix = raw, ""
    span = _find_code_span(
        stem,
        exclude_prefixes=exclude_prefixes,
        custom_prefixes=custom_prefixes,
        pattern_mode=pattern_mode,
        include_fc2=include_fc2,
    )
    new_stem = stem
    if span:
        start, end, code = span
        new_stem = stem[:start] + code + stem[end:]
    new_stem = _LTX_RE.sub("LTX", new_stem)
    return new_stem + suffix


class Pan115(object):
    def __init__(self, cookie, interval=0.5, proxy=""):
        self.cookie = cookie.strip()
        self.interval = max(0.0, float(interval or 0))
        self._last_request = 0.0
        if proxy:
            handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        else:
            handler = urllib.request.ProxyHandler({})
        self.opener = urllib.request.build_opener(handler)

    def _request(self, method, path, params=None, form=None):
        if self.interval:
            wait = self.interval - (time.time() - self._last_request)
            if wait > 0:
                time.sleep(wait)
        url = API_BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None
        headers = {
            "Cookie": self.cookie,
            "Referer": "https://115.com/",
            "Origin": "https://115.com",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
        }
        if form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=30) as response:
                body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace") if exc.fp else ""
            raise RuntimeError("115 接口 HTTP %s：%s" % (exc.code, body[:200]))
        except urllib.error.URLError as exc:
            raise RuntimeError("115 接口连接失败：%s" % exc.reason)
        finally:
            self._last_request = time.time()
        try:
            payload = json.loads(body)
        except ValueError:
            raise RuntimeError("115 接口返回非 JSON（Cookie 可能已失效）：%s" % body[:200])
        if isinstance(payload, dict):
            state = payload.get("state")
            errno = payload.get("errno")
            if state is False or (errno not in (None, 0, "0") and state is not True):
                message = (
                    payload.get("error")
                    or payload.get("msg")
                    or payload.get("message")
                    or ("errno=%s" % errno)
                )
                raise RuntimeError("115 接口报错：%s" % message)
        return payload

    def list_dir(self, cid):
        items = []
        offset = 0
        limit = 1000
        while True:
            payload = self._request(
                "GET",
                "/files",
                params={
                    "aid": 1,
                    "cid": cid,
                    "o": "user_ptime",
                    "asc": 0,
                    "offset": offset,
                    "show_dir": 1,
                    "limit": limit,
                    "snap": 0,
                    "natsort": 1,
                    "format": "json",
                },
            )
            batch = payload.get("data") or payload.get("list") or []
            if not isinstance(batch, list):
                batch = []
            items.extend(batch)
            offset += len(batch)
            total = payload.get("count") or payload.get("total") or 0
            try:
                total = int(total)
            except (TypeError, ValueError):
                total = 0
            if not batch or len(batch) < limit or (total and offset >= total):
                break
            if len(items) >= MAX_SCAN_ITEMS:
                break
        return items

    def create_folder(self, parent_cid, folder_name):
        """在 parent_cid 下创建文件夹，返回新 cid；已存在返回 None（调用方重列复用）。"""
        try:
            payload = self._request(
                "POST", "/files/add",
                form={"pid": str(parent_cid), "cname": folder_name},
            )
        except RuntimeError as exc:
            # 115 已存在 errno=20004：不算失败，调用方重列目录复用已有文件夹。
            if "20004" in str(exc) or "已存在" in str(exc):
                return None
            raise
        if isinstance(payload, dict):
            cid = payload.get("cid") or payload.get("file_id") or payload.get("id")
            if not cid and isinstance(payload.get("data"), dict):
                cid = payload["data"].get("cid") or payload["data"].get("file_id")
            if cid:
                return str(cid)
            # 有些返回只给 file_name：调用方重列目录找名字即可。
            return None
        return None

    def move(self, item_id, target_cid):
        return self._request(
            "POST", "/files/move", form={"pid": target_cid, "fid": item_id}
        )

    def rename(self, item_id, new_name):
        return self._request(
            "POST", "/files/edit", form={"fid": item_id, "file_name": new_name}
        )


def _collect_files(client, root_cid, recursive):
    """收集 root_cid 下的文件，返回 (files, truncated)。

    每条 file 带 _parent_cid / _parent_name。递归时也会扫入番号文件夹，
    以便在 execute 里把已在同名文件夹内的文件计入 skipped_already，
    而不是静默漏掉；这类文件不会再被移动。
    """
    files = []
    truncated = False
    stack = [(str(root_cid), 0, "")]
    visited = set()
    while stack:
        cid, depth, parent_name = stack.pop()
        if cid in visited or depth > MAX_DEPTH:
            continue
        visited.add(cid)
        for item in client.list_dir(cid):
            if _is_folder(item):
                if recursive:
                    folder_name = _item_name(item)
                    folder_id = _item_id(item)
                    if folder_id:
                        stack.append((folder_id, depth + 1, folder_name))
            else:
                entry = dict(item)
                entry["_parent_cid"] = cid
                entry["_parent_name"] = parent_name
                files.append(entry)
                if len(files) >= MAX_SCAN_ITEMS:
                    truncated = True
                    return files, truncated
    return files, truncated


def _validate(params):
    auth_mode = params.get("auth_mode") or "inherit"
    if auth_mode not in ("inherit", "manual"):
        raise ValueError("未知凭据来源：%s" % auth_mode)
    cookie = str(params.get("cookie") or "").strip()
    openapi_token = str(params.get("openapi_token") or "").strip()
    openapi_base_url = str(
        params.get("openapi_base_url") or "http://127.0.0.1:12366"
    ).strip().rstrip("/")
    if auth_mode == "manual":
        if not cookie:
            raise ValueError("手动模式请填写 115 Cookie，或切换为继承模式")
        for key in ("UID=", "CID=", "SEID="):
            if key not in cookie:
                raise ValueError("Cookie 缺少 %s，请重新从浏览器复制完整 Cookie" % key)
    else:
        if not openapi_token:
            raise ValueError(
                "继承模式请填写 TgtoDrive OpenAPI 令牌"
                "（实用工具 → OpenAPI 创建），或切换为手动模式"
            )
        if not openapi_base_url.startswith(("http://", "https://")):
            raise ValueError("TgtoDrive 地址必须以 http:// 或 https:// 开头")
    scan_cid = str(params.get("scan_cid") or "").strip()
    if not scan_cid:
        raise ValueError("请填写 scan_cid")
    if not scan_cid.isdigit():
        raise ValueError("scan_cid 必须是数字目录 ID，当前值：%s" % scan_cid)
    if scan_cid == "0":
        raise ValueError("扫描目录不能是根目录 0，请填具体的待整理目录 ID")
    pattern_mode = params.get("pattern_mode") or "general"
    if pattern_mode not in ("general", "whitelist"):
        raise ValueError("未知识别模式：%s" % pattern_mode)
    custom_prefixes = _parse_prefixes(params.get("custom_prefixes"))
    if pattern_mode == "whitelist" and not custom_prefixes:
        raise ValueError("白名单模式请填写自定义厂商前缀，如 SSIS,IPX,JUL")
    return {
        "auth_mode": auth_mode,
        "cookie": cookie,
        "openapi_token": openapi_token,
        "openapi_base_url": openapi_base_url,
        "scan_cid": scan_cid,
        "recursive": _parse_bool(params.get("recursive", True), True, "recursive"),
        "pattern_mode": pattern_mode,
        "custom_prefixes": custom_prefixes,
        "exclude_prefixes": _parse_prefixes(params.get("exclude_prefixes")),
        "include_fc2": _parse_bool(params.get("include_fc2", False), False, "include_fc2"),
        "move_related": _parse_bool(params.get("move_related", True), True, "move_related"),
        "rename_code": _parse_bool(params.get("rename_code", True), True, "rename_code"),
        "dry_run": _parse_bool(params.get("dry_run", True), True, "dry_run"),
        "video_exts": _parse_exts(params.get("video_exts")),
        "related_exts": _parse_exts(params.get("related_exts")),
        "max_actions": max(1, int(params.get("max_actions") or 100)),
        "interval": float(params.get("interval_seconds") or 0),
        "proxy": str(params.get("proxy") or "").strip(),
    }


def execute(params, client):
    cfg = _validate(params)
    if not cfg["video_exts"]:
        raise ValueError("视频扩展名不能为空")
    dry = cfg["dry_run"]
    prefix = "[演练] " if dry else ""
    files, truncated = _collect_files(client, cfg["scan_cid"], cfg["recursive"])

    actions = []
    errors = []
    skipped_no_code = []
    skipped_already = []
    already_items = []
    skipped_other = 0

    # 按 (父目录, 番号) 分组，保持首次出现顺序，同一番号只建一次文件夹。
    groups = {}
    group_order = []
    for item in files:
        name = _item_name(item)
        ext = _file_ext(name)
        is_video = ext in cfg["video_exts"]
        is_related = cfg["move_related"] and ext in cfg["related_exts"]
        if not is_video and not is_related:
            skipped_other += 1
            continue
        code = extract_code(
            name,
            exclude_prefixes=cfg["exclude_prefixes"],
            custom_prefixes=cfg["custom_prefixes"],
            pattern_mode=cfg["pattern_mode"],
            include_fc2=cfg["include_fc2"],
        )
        if not code:
            skipped_no_code.append(name)
            continue
        parent_cid = str(item.get("_parent_cid") or cfg["scan_cid"])
        parent_name = str(item.get("_parent_name") or "")
        if _is_code_folder(parent_name) and parent_name.strip().upper() == code:
            skipped_already.append(name)
            already_items.append((item, code))
            continue
        key = (parent_cid, code)
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(item)

    print(
        "扫描完成：共 %d 个文件，可处理 %d 个，分组 %d 个番号%s"
        % (
            len(files),
            sum(len(v) for v in groups.values()) + len(skipped_no_code) + len(skipped_already),
            len(groups),
            "，已达扫描上限截断" if truncated else "",
        )
    )
    if skipped_no_code:
        print("无番号、跳过 %d 个：%s" % (len(skipped_no_code), "、".join(skipped_no_code[:10])))
    if skipped_already:
        print("已在同名番号文件夹内、跳过 %d 个" % len(skipped_already))

    # 父目录下的文件夹名 -> cid 缓存，避免同一番号反复列目录。
    folder_cache = {}

    def _find_folder(parent_cid, code):
        if parent_cid not in folder_cache:
            mapping = {}
            try:
                for entry in client.list_dir(parent_cid):
                    if _is_folder(entry):
                        mapping[_item_name(entry).strip().upper()] = _item_id(entry)
            except Exception as exc:
                raise RuntimeError("列出父目录失败：%s" % exc)
            folder_cache[parent_cid] = mapping
        return folder_cache[parent_cid].get(code.upper())

    # 重命名：番号小写改大写，ltx 改 LTX，-C 后缀原样保留；失败不阻塞移动。
    rename_counts = {"renamed": 0, "would_rename": 0}

    def _rename_one(item, code):
        name = _item_name(item)
        if not cfg["rename_code"]:
            return name
        new_name = normalize_filename(
            name,
            exclude_prefixes=cfg["exclude_prefixes"],
            custom_prefixes=cfg["custom_prefixes"],
            pattern_mode=cfg["pattern_mode"],
            include_fc2=cfg["include_fc2"],
        )
        if new_name == name:
            return name
        if dry:
            rename_counts["would_rename"] += 1
            print("%s将重命名：%s -> %s" % (prefix, name, new_name))
            return new_name
        try:
            client.rename(_item_id(item), new_name)
        except Exception as exc:
            errors.append({"name": name, "error": "重命名失败：%s" % exc})
            print("重命名失败：%s：%s" % (name, exc))
            return name
        rename_counts["renamed"] += 1
        print("%s已重命名：%s -> %s" % (prefix, name, new_name))
        return new_name

    # 已在同名番号文件夹内的文件不移动，但仍按规则重命名。
    for item, code in already_items:
        new_name = _rename_one(item, code)
        if new_name != _item_name(item):
            actions.append(
                {
                    "name": _item_name(item),
                    "new_name": new_name,
                    "code": code,
                    "folder": "已在同名文件夹内",
                    "status": "待执行" if dry else "已完成",
                }
            )

    handled = 0
    created_folders = 0
    reused_folders = 0
    for parent_cid, code in group_order:
        if handled >= cfg["max_actions"]:
            print("已达单次处理上限 %d，其余留到下一轮" % cfg["max_actions"])
            break
        items = groups[(parent_cid, code)]
        target_cid = _find_folder(parent_cid, code)
        folder_status = "复用已有"
        if not target_cid:
            if dry:
                folder_status = "将新建"
            else:
                try:
                    new_cid = client.create_folder(parent_cid, code)
                except Exception as exc:
                    errors.append({"name": code, "error": str(exc)})
                    print("创建文件夹失败：%s：%s" % (code, exc))
                    continue
                if new_cid:
                    target_cid = new_cid
                    folder_cache.setdefault(parent_cid, {})[code.upper()] = target_cid
                else:
                    # 创建返回无 cid（或已存在）：重列一次找名字。
                    folder_cache.pop(parent_cid, None)
                    target_cid = _find_folder(parent_cid, code)
                    if not target_cid:
                        errors.append({"name": code, "error": "创建后仍找不到文件夹"})
                        print("创建文件夹失败：%s：创建后仍找不到文件夹" % code)
                        continue
                created_folders += 1
                folder_status = "已新建"
        else:
            reused_folders += 1
        for item in items:
            if handled >= cfg["max_actions"]:
                break
            name = _item_name(item)
            try:
                new_name = _rename_one(item, code)
                if not dry:
                    client.move(_item_id(item), target_cid)
                handled += 1
                actions.append(
                    {
                        "name": name,
                        "new_name": new_name,
                        "code": code,
                        "folder": folder_status,
                        "status": "待执行" if dry else "已完成",
                    }
                )
                if new_name != name:
                    print("%s%s -> %s -> %s/ （%s）%s" % (prefix, name, new_name, code, folder_status, "待执行" if dry else "已完成"))
                else:
                    print("%s%s -> %s/ （%s）%s" % (prefix, name, code, folder_status, "待执行" if dry else "已完成"))
            except Exception as exc:
                errors.append({"name": name, "error": str(exc)})
                print("移动失败：%s：%s" % (name, exc))

    summary = {
        "dry_run": dry,
        "scanned_files": len(files),
        "groups": len(groups),
        "handled": handled,
        "renamed": rename_counts["renamed"],
        "would_rename": rename_counts["would_rename"],
        "rename_code": cfg["rename_code"],
        "created_folders": created_folders if not dry else 0,
        "would_create_folders": sum(
            1 for (pc, c) in group_order if not folder_cache.get(pc, {}).get(c.upper())
        ) if dry else 0,
        "reused_folders": reused_folders,
        "skipped_no_code": len(skipped_no_code),
        "skipped_already": len(skipped_already),
        "skipped_other": skipped_other,
        "skipped_by_cap": max(0, sum(len(v) for v in groups.values()) - handled),
        "truncated": truncated,
        "actions": actions[:100],
        "errors": errors[:100],
        "no_code_files": skipped_no_code[:100],
    }
    if dry:
        print("演练模式：以上均未真正建文件夹/移动/重命名，确认无误后关闭演练模式再运行。")
    return summary


def fetch_inherited_cookie(base_url, token, opener=None):
    """凭 TgtoDrive OpenAPI 令牌临时取得宿主保存的 115 Cookie。

    只返回给调用方在本轮内存中使用；不打印、不落盘。
    """
    url = base_url.rstrip("/") + "/api/115/openapi-cookie"
    request = urllib.request.Request(
        url,
        data=b"{}",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    if opener is None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15) as response:
            body = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        hints = {
            401: "OpenAPI 令牌无效或已撤销，请在「实用工具 → OpenAPI」重新创建",
            403: "OpenAPI 令牌无权读取 115 Cookie",
            503: "TgtoDrive 当前没有可用的 115 Cookie，请先在宿主里登录 115",
        }
        raise RuntimeError(
            "继承 115 Cookie 失败（HTTP %s）：%s"
            % (exc.code, hints.get(exc.code, "请检查 TgtoDrive 地址与令牌"))
        )
    except urllib.error.URLError as exc:
        raise RuntimeError(
            "连不上 TgtoDrive（%s），请检查插件表单里的 TgtoDrive 地址" % exc.reason
        )
    try:
        payload = json.loads(body)
    except ValueError:
        raise RuntimeError("继承 115 Cookie 失败：TgtoDrive 返回非 JSON")
    cookie = str(payload.get("cookie") or "").strip()
    if not payload.get("success") or not cookie:
        raise RuntimeError("继承 115 Cookie 失败：宿主未返回 Cookie，请先在 TgtoDrive 里登录 115")
    return cookie


def run(params, context):
    cfg = _validate(params)
    if cfg["auth_mode"] == "inherit":
        cookie = fetch_inherited_cookie(cfg["openapi_base_url"], cfg["openapi_token"])
        print("已继承 TgtoDrive 当前的 115 登录态（Cookie 仅在本轮内存中使用）")
    else:
        cookie = cfg["cookie"]
    client = Pan115(cookie, interval=cfg["interval"], proxy=cfg["proxy"])
    return execute(params, client)

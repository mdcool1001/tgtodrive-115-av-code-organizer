import ast
import importlib.util
import pathlib
import unittest

PATH = pathlib.Path(__file__).with_name("pan115_av_code_organizer.py")
spec = importlib.util.spec_from_file_location("plugin", PATH)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

COOKIE = "UID=1; CID=2; SEID=3; KID=4"


def file(fid, name, pid="100"):
    return {"fid": fid, "n": name, "pid": pid}


def folder(cid, name, pid="100"):
    return {"cid": cid, "n": name, "pid": pid, "fc": 1}


class FakeClient:
    def __init__(self, tree):
        self.tree = {str(k): list(v) for k, v in tree.items()}
        self.moves = []
        self.creates = []
        self.renames = []

    def list_dir(self, cid):
        return list(self.tree.get(str(cid), []))

    def create_folder(self, parent_cid, folder_name):
        self.creates.append((str(parent_cid), folder_name))
        new_cid = "900" + str(len(self.creates))
        # 模拟 115：新文件夹出现在父目录列表里
        self.tree.setdefault(str(parent_cid), []).append(
            folder(new_cid, folder_name, pid=str(parent_cid))
        )
        return new_cid

    def move(self, item_id, target_cid):
        self.moves.append((str(item_id), str(target_cid)))
        return {"state": True}

    def rename(self, item_id, new_name):
        self.renames.append((str(item_id), new_name))
        return {"state": True}


def base_params(**kw):
    params = {
        "auth_mode": "manual",
        "openapi_token": "",
        "openapi_base_url": "http://127.0.0.1:12366",
        "cookie": COOKIE,
        "scan_cid": "100",
        "recursive": True,
        "pattern_mode": "general",
        "custom_prefixes": "",
        "exclude_prefixes": "X264,X265,HEVC,H264,H265,AVC,AAC,DTS,AC3,HDR,SDR,UHD,WEB,DL,BDRIP,REMUX,FLAC,MP4,MKV",
        "include_fc2": False,
        "move_related": True,
        "rename_code": True,
        "dry_run": True,
        "video_exts": "mkv,mp4,iso",
        "related_exts": "srt,ass,nfo,jpg",
        "max_actions": 100,
        "interval_seconds": 0,
        "proxy": "",
    }
    params.update(kw)
    return params


class TestManifest(unittest.TestCase):
    def test_manifest_is_literal(self):
        tree = ast.parse(PATH.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and node.targets[0].id == "PLUGIN_MANIFEST":
                manifest = ast.literal_eval(node.value)
                break
        else:
            self.fail("PLUGIN_MANIFEST not found")
        self.assertEqual(manifest["version"], "1.1.0")
        names = [i["name"] for i in manifest["inputs"]]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("scan_cid", names)
        self.assertIn("dry_run", names)
        self.assertIn("rename_code", names)


class TestExtractCode(unittest.TestCase):
    def test_common_codes(self):
        cases = {
            "SSIS-123.mp4": "SSIS-123",
            "ssis123.mp4": "SSIS-123",
            "SSIS_123.mp4": "SSIS-123",
            "[SSIS-123] 标题.mp4": "SSIS-123",
            "SSIS-123-C.mp4": "SSIS-123",
            "SSIS-123 4K.mp4": "SSIS-123",
            "MIDE-456.mp4": "MIDE-456",
            "mide456.mkv": "MIDE-456",
            "JUL-789.mp4": "JUL-789",
            "IPX-001.mp4": "IPX-001",
            "IPZZ-123.mp4": "IPZZ-123",
            "FSDSS-123.mp4": "FSDSS-123",
            "MIAA-123.mp4": "MIAA-123",
            "DASS-123.mp4": "DASS-123",
            "CAWD-123.mp4": "CAWD-123",
            "SONE-123.mp4": "SONE-123",
            "hhd800.com@SSIS-123.mp4": "SSIS-123",
            "SSIS-123 1080p.mp4": "SSIS-123",
            "ABP-123.mp4": "ABP-123",
            "STAR-001.mp4": "STAR-001",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(plugin.extract_code(name), expected)

    def test_no_code(self):
        for name in ["Big.Movie.mkv", "NoCode.mp4", "1080p.mp4", "X264-123.mp4", "HEVC-123.mp4"]:
            with self.subTest(name=name):
                self.assertIsNone(plugin.extract_code(name))

    def test_fc2_excluded_by_default(self):
        self.assertIsNone(plugin.extract_code("FC2-PPV-123456.mp4"))
        self.assertIsNone(plugin.extract_code("FC2-123456.mp4"))
        self.assertEqual(
            plugin.extract_code("FC2-PPV-123456.mp4", include_fc2=True),
            "FC2-PPV-123456",
        )

    def test_whitelist(self):
        self.assertEqual(
            plugin.extract_code("SSIS-123.mp4", pattern_mode="whitelist", custom_prefixes={"SSIS"}),
            "SSIS-123",
        )
        self.assertIsNone(
            plugin.extract_code("MIDE-456.mp4", pattern_mode="whitelist", custom_prefixes={"SSIS"}),
        )

    def test_custom_long_prefix(self):
        self.assertEqual(
            plugin.extract_code("ABCDEFG-123.mp4", custom_prefixes={"ABCDEFG"}),
            "ABCDEFG-123",
        )


class TestNormalizeFilename(unittest.TestCase):
    def test_lowercase_code_to_upper(self):
        cases = {
            "ssis-123.mp4": "SSIS-123.mp4",
            "ssis123.mp4": "SSIS-123.mp4",
            "ssis_123.mp4": "SSIS-123.mp4",
            "mide456.mkv": "MIDE-456.mkv",
            "SSIS-123.mp4": "SSIS-123.mp4",
            "SSIS-123.MP4": "SSIS-123.MP4",
            "[ssis-123] 标题.mp4": "[SSIS-123] 标题.mp4",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(plugin.normalize_filename(name), expected)

    def test_c_suffix_kept_as_is(self):
        # -C 后缀原样保留，不删除、不改大小写
        self.assertEqual(plugin.normalize_filename("ssis-123-C.mp4"), "SSIS-123-C.mp4")
        self.assertEqual(plugin.normalize_filename("ssis-123-c.mp4"), "SSIS-123-c.mp4")
        self.assertEqual(plugin.normalize_filename("SSIS-123-C.mp4"), "SSIS-123-C.mp4")
        self.assertEqual(plugin.normalize_filename("ssis-123-UC.mp4"), "SSIS-123-UC.mp4")

    def test_ltx_to_upper(self):
        cases = {
            "ltx-123.mp4": "LTX-123.mp4",
            "LTX-123.mp4": "LTX-123.mp4",
            "ssis-123-ltx.mp4": "SSIS-123-LTX.mp4",
            "ssis-123 ltx.mp4": "SSIS-123 LTX.mp4",
            "ltx ssis-123.mp4": "LTX SSIS-123.mp4",
            "ssis-123-ltx.srt": "SSIS-123-LTX.srt",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(plugin.normalize_filename(name), expected)

    def test_ltx_inside_word_unchanged(self):
        # 长单词里的 ltx 不动（altx-123 本身符合番号格式时按番号处理，不在此测）
        self.assertEqual(plugin.normalize_filename("altx.mp4"), "altx.mp4")
        self.assertEqual(plugin.normalize_filename("myaltxfile.mp4"), "myaltxfile.mp4")
        self.assertEqual(plugin.normalize_filename("SSIS-123.mp4"), "SSIS-123.mp4")

    def test_no_code_only_ltx(self):
        self.assertEqual(plugin.normalize_filename("something ltx.mp4"), "something LTX.mp4")
        self.assertEqual(plugin.normalize_filename("Big.Movie.mkv"), "Big.Movie.mkv")

    def test_sis001_not_a_code(self):
        self.assertEqual(plugin.normalize_filename("SIS001 ssis-123.mp4"), "SIS001 SSIS-123.mp4")


class TestOrganize(unittest.TestCase):
    def test_dry_run_creates_nothing(self):
        tree = {
            "100": [file("1", "SSIS-123.mp4"), file("2", "MIDE-456.mp4"), file("3", "NoCode.mp4")]
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(), client)
        self.assertEqual(result["groups"], 2)
        self.assertEqual(result["handled"], 2)
        self.assertEqual(result["skipped_no_code"], 1)
        self.assertEqual(client.moves, [])
        self.assertEqual(client.creates, [])

    def test_same_code_one_folder(self):
        tree = {
            "100": [
                file("1", "SSIS-123.mp4"),
                file("2", "SSIS-123.srt"),
                file("3", "SSIS-123.jpg"),
                file("4", "MIDE-456.mp4"),
            ]
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["handled"], 4)
        # SSIS-123 建 1 次，MIDE-456 建 1 次
        self.assertEqual(len(client.creates), 2)
        self.assertEqual(sorted(c[1] for c in client.creates), ["MIDE-456", "SSIS-123"])
        # 同番号的 3 个文件移到同一个目标 cid
        ssis_target = [t for (fid, t) in client.moves if fid in ("1", "2", "3")]
        self.assertEqual(len(set(ssis_target)), 1)
        self.assertEqual(len(client.moves), 4)

    def test_reuse_existing_folder(self):
        tree = {
            "100": [file("1", "SSIS-123.mp4"), folder("200", "SSIS-123")]
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["reused_folders"], 1)
        self.assertEqual(client.creates, [])
        self.assertEqual(client.moves, [("1", "200")])

    def test_already_organized_skipped(self):
        tree = {
            "100": [folder("200", "SSIS-123")],
            "200": [file("1", "SSIS-123.mp4")],
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["skipped_already"], 1)
        self.assertEqual(result["handled"], 0)
        self.assertEqual(client.moves, [])
        self.assertEqual(client.renames, [])

    def test_rename_lowercase_before_move(self):
        tree = {"100": [file("1", "ssis-123.mp4"), file("2", "SSIS-456.mp4")]}
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["handled"], 2)
        self.assertEqual(result["renamed"], 1)
        self.assertEqual(client.renames, [("1", "SSIS-123.mp4")])
        self.assertEqual(len(client.moves), 2)

    def test_rename_dry_run_no_call(self):
        tree = {"100": [file("1", "ssis-123.mp4"), file("2", "ssis-123-ltx.mp4")]}
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=True), client)
        self.assertEqual(result["would_rename"], 2)
        self.assertEqual(result["renamed"], 0)
        self.assertEqual(client.renames, [])
        self.assertEqual(client.moves, [])

    def test_rename_off(self):
        tree = {"100": [file("1", "ssis-123.mp4")]}
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False, rename_code=False), client)
        self.assertEqual(result["handled"], 1)
        self.assertEqual(result["renamed"], 0)
        self.assertEqual(client.renames, [])

    def test_already_organized_lowercase_still_renamed(self):
        tree = {
            "100": [folder("200", "SSIS-123")],
            "200": [file("1", "ssis-123.mp4")],
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["handled"], 0)
        self.assertEqual(result["renamed"], 1)
        self.assertEqual(client.renames, [("1", "SSIS-123.mp4")])
        self.assertEqual(client.moves, [])

    def test_rename_failure_does_not_block_move(self):
        class BoomRenameClient(FakeClient):
            def rename(self, item_id, new_name):
                raise RuntimeError("boom")

        tree = {"100": [file("1", "ssis-123.mp4")]}
        client = BoomRenameClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["handled"], 1)
        self.assertEqual(result["renamed"], 0)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(len(client.moves), 1)

    def test_rename_api_form(self):
        client = plugin.Pan115(COOKIE, interval=0)
        seen = {}

        def _capture(method, path, params=None, form=None):
            seen.update(method=method, path=path, form=form)
            return {"state": True}

        client._request = _capture
        client.rename("42", "SSIS-123.mp4")
        self.assertEqual((seen["method"], seen["path"]), ("POST", "/files/edit"))
        self.assertEqual(seen["form"], {"fid": "42", "file_name": "SSIS-123.mp4"})

    def test_recursive_creates_in_parent(self):
        tree = {
            "100": [folder("200", "Sub")],
            "200": [file("1", "JUL-789.mp4")],
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        self.assertEqual(result["handled"], 1)
        # 文件夹建在文件原来的父目录 200 下，不是扫描根 100
        self.assertEqual(client.creates, [("200", "JUL-789")])

    def test_flat_only_top_level(self):
        tree = {
            "100": [file("1", "SSIS-123.mp4"), folder("200", "Sub")],
            "200": [file("2", "MIDE-456.mp4")],
        }
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False, recursive=False), client)
        self.assertEqual(result["handled"], 1)
        self.assertEqual(client.moves[0][0], "1")

    def test_move_related_off(self):
        tree = {"100": [file("1", "SSIS-123.mp4"), file("2", "SSIS-123.srt")]}
        client = FakeClient(tree)
        result = plugin.execute(base_params(dry_run=False, move_related=False), client)
        self.assertEqual(result["handled"], 1)
        self.assertEqual(result["skipped_other"], 1)

    def test_create_folder_20004_reused(self):
        class ExistsClient(FakeClient):
            def create_folder(self, parent_cid, folder_name):
                self.creates.append((str(parent_cid), folder_name))
                return None  # 模拟 115 返回无 cid / errno 20004

        tree = {"100": [file("1", "SSIS-123.mp4"), folder("200", "SSIS-123")]}
        client = ExistsClient(tree)
        result = plugin.execute(base_params(dry_run=False), client)
        # 已有文件夹时根本不会调 create；此用例确认复用路径：
        self.assertEqual(result["handled"], 1)

    def test_create_folder_returns_cid_variants(self):
        client = plugin.Pan115(COOKIE, interval=0)
        client._request = lambda method, path, params=None, form=None: {"state": True, "cid": "777"}
        self.assertEqual(client.create_folder("100", "SSIS-123"), "777")
        client._request = lambda method, path, params=None, form=None: {"state": True, "data": {"cid": "778"}}
        self.assertEqual(client.create_folder("100", "SSIS-123"), "778")
        client._request = lambda method, path, params=None, form=None: {"state": True, "file_name": "SSIS-123"}
        self.assertIsNone(client.create_folder("100", "SSIS-123"))

    def test_create_folder_20004_returns_none(self):
        client = plugin.Pan115(COOKIE, interval=0)

        def _raise(*args, **kwargs):
            raise RuntimeError("115 接口报错：errno=20004")

        client._request = _raise
        self.assertIsNone(client.create_folder("100", "SSIS-123"))

    def test_dry_run_string(self):
        tree = {"100": [file("1", "SSIS-123.mp4")]}
        client = FakeClient(tree)
        plugin.execute(base_params(dry_run="false"), client)
        self.assertEqual(len(client.moves), 1)

    def test_dry_run_unknown_raises(self):
        with self.assertRaises(ValueError):
            plugin._validate(base_params(dry_run="maybe"))

    def test_scan_root_zero_raises(self):
        with self.assertRaises(ValueError):
            plugin._validate(base_params(scan_cid="0"))

    def test_whitelist_requires_prefixes(self):
        with self.assertRaises(ValueError):
            plugin._validate(base_params(pattern_mode="whitelist", custom_prefixes=""))


if __name__ == "__main__":
    unittest.main(verbosity=2)

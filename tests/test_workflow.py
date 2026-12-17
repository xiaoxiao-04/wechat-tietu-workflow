import unittest
import json
import subprocess
import sys
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts/workflow.py"
AUTH = ("--已授权", "--账号", "测试号")


class Workflow(unittest.TestCase):
    def cmd(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-X", "utf8", str(CLI), *args],
                                env=self.env, capture_output=True)
        if ok is not None:
            self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.returncode

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = dict(os.environ, WECHAT_TIETU_ZH_HOME=tmp.name)
        self.file = Path(tmp.name) / "config.json"
        self.cmd("初始化")
        self.cfg = json.loads(self.file.read_text(encoding="utf8"))

    def conf(self, **kw):
        self.cfg.update(kw)
        self.file.write_text(json.dumps(self.cfg), encoding="utf8")

    def prepare(self, mode):
        self.conf(公众号名称="测试号", 运行模式=mode)
        self.cmd("占位", "1", "示例")
        self.cmd("更新", "1", "已备稿", "标题")

    def test_bound_default(self):
        self.env["WECHAT_TIETU_ZH_HOME"] = str(self.file.parent / "bound")
        self.cmd("初始化", "--账号", "测试号")
        cfg = json.loads((self.file.parent / "bound/config.json").read_text(encoding="utf8"))
        self.assertEqual(cfg["运行模式"], "自动发表")
        for n in ("1", "2", "3"):
            self.cmd("占位", n, "选题"+n)
            self.cmd("更新", n, "已备稿", "标题")
            for state in ("上传中", "提交中"):
                self.cmd("更新", n, state, "模拟核对", *AUTH)
            self.cmd("更新", n, "已发布", "模拟记录")
            self.cmd("更新", n, "上传中", "重复", *AUTH, ok=False)

    def test_custom(self):
        self.conf(内容赛道="自定义", 发布时间=["20:00"])
        self.cmd("自检", ok=False)
        self.conf(自定义赛道="新手养猫", 图片风格="手绘插画")
        self.cmd("自检")
        self.cmd("初始化", ok=False)
        self.cmd("占位", "2", "猫", ok=False)
        self.conf(发布时间=["24:00"])
        self.cmd("自检", ok=False)

    def test_duplicate(self):
        self.cmd("占位", "1", "AI 新品")
        self.cmd("占位", "2", "ａｉ-新品", ok=False)
        self.cmd("占位", "1", "其他", ok=False)

    def test_default(self):
        self.prepare("仅生成")
        self.cmd("更新", "1", "上传中", "核对", *AUTH, ok=False)

    def test_review(self):
        self.prepare("人工审核")
        self.cmd("更新", "1", "上传中", "核对", *AUTH)
        self.cmd("更新", "1", "提交中", "确认", *AUTH, ok=False)
        self.cmd("更新", "1", "已存草稿", "草稿")

    def test_concurrent(self):
        self.prepare("自动发表")
        self.cmd("更新", "1", "上传中", "核对", ok=False)
        self.cmd("更新", "1", "上传中", "核对", "--已授权", "--账号", "错号", ok=False)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.cmd("更新", "1", "上传中",
                                "核对", *AUTH, ok=None), range(2)))
        self.assertEqual(sorted(results), [0, 1])
        self.cmd("更新", "1", "提交中", "预览", *AUTH)
        for state in ("待扫码", "状态未知", "审核中", "已发布"):
            self.cmd("更新", "1", state, "模拟核对")
            self.cmd("更新", "1", "提交中", "重发", *AUTH, ok=False)


if __name__ == "__main__":
    unittest.main()

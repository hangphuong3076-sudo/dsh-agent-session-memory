from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

import memory
import zstandard


def fixture(root, name, project, title, user, suffix=".zstd"):
    folder = root / project / ("session-" + name)
    folder.mkdir(parents=True)
    events = [
        dict(type="session", id=name, cwd="E:/" + project, delegationDepth=0),
        dict(type="session/title", data=dict(title=title)),
        dict(type="user/message", seq=1, time=100, data=dict(source={"kind":"runtime-context"},
             content=[{"type":"text","text":"绝密伪命中"}])),
        dict(type="user/message", seq=2, time=150, data=dict(source={"kind":"user"},
             content=[{"type":"text","text":user}])),
        dict(type="assistant/message", seq=3, time=200, data={"message":{"content":[
            {"type":"text","text":"下一步检查 export.py。"}]}})]
    path = folder/("session.v4.jsonl"+suffix)
    path.write_bytes(b"".join(zstandard.ZstdCompressor().compress(
        (json.dumps(e,ensure_ascii=False)+"\n").encode()) for e in events))
    return path


class DesktopHistory(unittest.TestCase):
    @patch.dict("os.environ", {"AGENT_MEMORY_USER_DIR":"nonexistent-test-home","AGENT_MEMORY_ZCODE_DB": "nonexistent-test-database.sqlite"})
    def test_choose_exact_quote_and_resume_parallel_projects(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"sessions"
            first = fixture(root,"alpha","绘图甲","SVG 导出","导出图形，请保留 SVG 图层。")
            fixture(root,"beta","绘图乙","正文排版","建议 PNG 导出，仅用于预览。")
            fixture(root,"self","接收方","导出","导出")
            db=memory.connect(Path(tmp)/"cache.db")
            try:
                def call(op,**kwargs):
                    return memory.dispatch(dict(op=op,chat="self",**kwargs),db,root)
                call("manual_refresh")
                found=call("search",query="SVG 导出")
                self.assertEqual([h["session"] for h in found["candidates"]],["alpha","beta"])
                self.assertEqual(found["status"],"choose")
                with self.assertRaises(ValueError):
                    call("quote",reference=found["candidates"][0]["hit"]["reference"])
                picked=call("select",number=2)
                self.assertEqual(picked["project"],"E:/绘图乙")
                ref=found["candidates"][1]["hit"]["reference"]
                self.assertEqual(call("quote",reference=ref)["quote"],"建议 PNG 导出，仅用于预览。")
                self.assertIn("export.py",picked["evidence"][-1]["quote"])
                with self.assertRaises(ValueError):
                    memory.dispatch(dict(op="select",chat="different-chat",number=2),db,root)
                self.assertFalse(call("search",query="绝密伪命中")["candidates"])
                self.assertEqual(len(call("search",query="")["candidates"]),2)
                first.unlink()
                self.assertTrue(call("search",query="SVG")["candidates"])
                call("manual_refresh")
                self.assertFalse(call("search",query="SVG")["candidates"])
            finally:
                db.close()

    def test_recent_preview_is_optional_and_uses_the_last_user_message(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"sessions"
            first = "第一次问题：" + "旧内容 / " * 30
            last = "最后一次问题：" + "中英文 mixed text / " * 30
            path = fixture(root, "recent", "项目", "最近会话", first)
            event = dict(type="user/message", seq=4, time=300, data=dict(source={"kind":"user"},
                         content=[{"type":"text","text":last}]))
            with path.open("ab") as session:
                session.write(zstandard.ZstdCompressor().compress((json.dumps(event,ensure_ascii=False)+"\n").encode()))
            db = memory.connect(Path(tmp)/"cache.db")
            try:
                memory.dispatch({"op":"manual_refresh"}, db, root)
                normal = memory.dispatch({"op":"recent", "limit":10}, db, root)
                again = memory.dispatch({"op":"recent", "limit":10}, db, root)
                preview = memory.dispatch({"op":"recent", "limit":10, "preview":True}, db, root)
                self.assertEqual(json.dumps(normal, ensure_ascii=False), json.dumps(again, ensure_ascii=False))
                self.assertEqual(set(normal["sessions"][0]), {"session","source","framework","title","project","updated"})
                self.assertNotIn("request", normal["sessions"][0])
                self.assertEqual(preview["sessions"][0]["request"], last[:200])
            finally:
                db.close()

    def test_dsh_chooses_v2_zstd_session_over_plain_and_unversioned_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"sessions"
            folder = root/"项目"/"session-versioned"
            folder.mkdir(parents=True)
            events = lambda title: [
                dict(type="session", id="versioned", cwd="E:/项目", delegationDepth=0),
                dict(type="session/title", data=dict(title=title)),
                dict(type="user/message", seq=1, time=100, data=dict(source={"kind":"user"},
                     content=[{"type":"text","text":title}]))]
            paths = [
                folder/"session.jsonl",
                folder/"session.jsonl.zstd",
                folder/"session.v2.jsonl.zstd",
            ]
            for path, title in zip(paths, ("plain", "compressed", "v2")):
                binary = "".join(json.dumps(event, ensure_ascii=False)+"\n" for event in events(title)).encode()
                path.write_bytes(zstandard.ZstdCompressor().compress(binary) if path.suffix==".zstd" else binary)
            db = memory.connect(Path(tmp)/"cache.db")
            try:
                result = memory._scan_dsh(db, root)
                self.assertEqual((result["files"], result["unreadable_files"]), (1, 0))
                rows = db.execute("SELECT path,title FROM sources WHERE path IN (?,?,?)",
                                  tuple(str(path) for path in paths)).fetchall()
                self.assertEqual([(row["path"], row["title"]) for row in rows], [(str(paths[-1]), "v2")])
            finally:
                db.close()

    def test_dsh_zstd_sessions_render_markdown(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"sessions"
            markdown = "# 标题\n\n- 中文列表\n- English item\n\n```python\nprint('ready')\n```"
            fixture(root, "zstd", "甲", "zstd", markdown, ".zstd")
            db = memory.connect(Path(tmp)/"cache.db")
            try:
                memory.dispatch({"op":"manual_refresh"}, db, root)
                transcript = memory.dispatch({"op":"transcript", "session":"zstd"}, db, root)
                html = transcript["turns"][0]["html"]
                self.assertIn("<ul>", html)
                self.assertIn("<pre><code class=\"language-python\">", html)
                self.assertNotIn("&lt;pre&gt;", html)
            finally:
                db.close()
if __name__=="__main__":
    unittest.main()

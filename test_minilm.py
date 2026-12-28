import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import memory
import minilm


class MiniLMIntegration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.db=memory.connect(self.folder/'fixture.sqlite')
        self.addCleanup(self.db.close)

    def seed(self,key,text,stamp='1'):
        memory.store_external(self.db,'kimi://'+key,stamp,'kimi:'+key,'','实验 '+key,100,[(1,'user',text,100)])

    def test_missing_model_keeps_exact_and_keyword_readable(self):
        self.seed('a','写作02 请保留离线版本。')
        minilm.schema(self.db)
        with patch.dict('os.environ',{'AGENT_MEMORY_MODEL_DIR':str(self.folder/'missing')}):
            self.assertIn('error',minilm.build(self.db))
            self.assertTrue(memory.search(self.db,'receiver','离线')['semantic_error'])
            exact=memory.search(self.db,'receiver','写作02')
            self.assertFalse(exact['semantic_error'])
            self.assertEqual(exact['candidates'][0]['session'],'kimi:a')

    def test_deployed_encoder_incremental_search_and_handoff(self):
        from importlib.util import find_spec
        missing=[name for name in ('onnxruntime','tokenizers') if not minilm.minilm_engine.available(name)]
        if missing:
            self.skipTest(f'未安装语义检索依赖 {", ".join(missing)}（find_spec 返回 None）')
        try:
            minilm.minilm_engine.probe('onnxruntime')
            minilm.minilm_engine.probe('tokenizers')
        except Exception as exc:  # installed but a DLL or binary cannot load
            self.skipTest(f'语义检索依赖导入失败：{type(exc).__name__}: {exc}')
        folder=minilm.model_folder()
        if not folder.is_dir():
            self.skipTest(f'本地模型目录不存在：{folder}')
        absent=[name for name in ('model_quantized.onnx','tokenizer.json') if not (folder/name).is_file()]
        if absent:
            self.skipTest(f'本地模型文件缺失：{", ".join(absent)}（目录 {folder}）')
        self.seed('a','我的自行车刹车坏了，需要更换制动器。')
        self.seed('b','蛋糕烘焙需要面粉和鸡蛋。')
        self.assertEqual(minilm.build(self.db)['updated'],2)
        self.assertEqual(minilm.build(self.db)['encoded'],0)
        # Exercise the independent semantic lane, even with no lexical posting.
        with self.db:self.db.execute('DELETE FROM idx')
        result=memory.search(self.db,'receiver','How can I repair the brakes on my bike?')
        match=result['candidates'][0]
        self.assertEqual(match['session'],'kimi:a')
        self.assertEqual(match['matched'],[])
        hit=match['semantic']
        self.assertTrue(memory.read_evidence(self.db,match['session'],hit['reference'])['text'].startswith(hit['quote'],hit['offset']))
        kept=memory.selection(self.db,'receiver',dict(op='select',number=1))
        self.assertEqual(kept['evidence'][0]['reference'],hit['reference'])
        self.seed('a','改为整理发票。','2')
        self.assertEqual(minilm.coverage(self.db)['indexed'],1)
        self.assertNotIn('kimi://a',minilm.retrieve(self.db,'bike brakes','')[0])
        self.assertEqual(minilm.build(self.db)['updated'],1)
        self.assertEqual(minilm.coverage(self.db)['indexed'],2)


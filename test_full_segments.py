import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory
import minilm


class FullSegments(unittest.TestCase):
    def test_long_message_and_historical_migration(self):
        from importlib.util import find_spec
        missing = []
        if not minilm.minilm_engine.available('onnxruntime'):
            missing.append('未安装 onnxruntime')
        if not minilm.minilm_engine.available('tokenizers'):
            missing.append('未安装 tokenizers')
        model = minilm.model_folder()/'model_quantized.onnx'
        if not model.exists():
            missing.append('缺少真实 MiniLM 权重 model_quantized.onnx（当前模型目录 ' + str(minilm.model_folder()) + '）')
        if missing:
            self.skipTest('真实 MiniLM 集成用例跳过：' + '；'.join(missing))
        filler='今天观察花圃里月季的生长，并记录每一株的高度。🙂\n'
        middle='配送遇到冰雪，货车改走南线，司机需要安装防滑链。'
        ending='最后决定将钢琴重新调音，检查琴弦的音高。'
        body=filler*90+middle*12+'\n'+filler*80+ending*10
        rows=[(str(i),'user' if i%2==0 else 'assistant','普通发言 '+str(i),100+i) for i in range(9)]
        rows.extend([('long','assistant',body,112),('doc','document','导入资料里的原话',114)])
        with tempfile.TemporaryDirectory() as folder:
            from contextlib import closing
            with closing(memory.connect(Path(folder)/'db')) as db:
                memory.store_external(db,'kimi://demo','v1','kimi:demo','','花圃实验',120,rows)
                db.executescript("CREATE TABLE minilm_sources(path TEXT PRIMARY KEY, stamp TEXT); INSERT INTO minilm_sources VALUES('kimi://demo','v1');")
                self.assertEqual(minilm.coverage(db)['indexed'],0)
                self.assertEqual(minilm.build(db)['updated'],1)
                def page(offset,query=''):
                    return memory.dispatch(dict(op='segments',session='kimi:demo',offset=offset,query=query),db,None)
                total=page(0)['total']
                self.assertGreater(total,12)
                hits=[h for offset in range(0,total,12) for h in page(offset)['hits']]
                self.assertEqual([h['slot'] for h in hits],list(range(total)))
                self.assertEqual(set(h['turn'] for h in hits),set(range(len(rows)+1)))
                long=[h for h in hits if h['turn']==10]
                covered=0
                for h in long:
                    pos,quote=h['offset'],h['quote']
                    self.assertEqual(body[pos:pos+len(quote)],quote)
                    self.assertLessEqual(pos,covered)
                    self.assertLessEqual(len(minilm.splitter(minilm.model_folder()).encode(quote).ids),128)
                    covered=max(covered,pos+len(quote))
                self.assertEqual(covered,len(body))
                for query,target in [('truck driver on icy roads needs snow chains','防滑链'),('tuning a piano and adjusting the pitch of its strings','琴弦')]:
                    hit=page(0,query)['hits'][0]
                    self.assertIn(target,hit['quote'])
                    best=minilm.retrieve(db,query,'')[0]['kimi://demo']
                    self.assertEqual(best['turn'],10)
                    self.assertIn(target,best['quote'])
                    original=memory.read_evidence(db,'kimi:demo',best['reference'])
                    self.assertTrue(original['text'].startswith(best['quote'],best['offset']))
                self.assertEqual(minilm.build(db)['encoded'],0)
                memory.store_external(db,'kimi://demo','v2','kimi:demo','','新标题',200,[('1','user','新内容',200)])
                self.assertEqual(page(0)['total'],0)
                self.assertEqual(minilm.build(db)['updated'],1)
                self.assertFalse(db.execute("SELECT 1 FROM full_vectors WHERE quote LIKE '%琴弦%'").fetchone())
                with self.assertRaises(ValueError):page(-12)

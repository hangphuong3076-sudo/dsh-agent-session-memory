"""Regression checks for ambiguous repetitions next to a typed value."""
import subprocess
import sys
import unittest
from pathlib import Path


class RepeatedWords(unittest.TestCase):
    def test_repeated_modifiers_do_not_stall_classification(self):
        # A stalled regex cannot be interrupted by a Python timer in the same process.
        probe = """
from statements import classify
from time import perf_counter
for word in ('可以', '需要', '的', '个', '允许', '单独', '全部', '可以需要', '还缺', '最终的', ' must be '):
    for text in ('写成'+word*40+'(SVG)', '只'+word*40+'(PDF)', 'SVG'+word*40+'(', '改'+word*40+'(PNG)'):
        t = perf_counter()
        classify('user', text)
        assert perf_counter()-t < .2, text
for word in ('把','用','按','以','将','按照','按用'):
    t = perf_counter()
    classify('assistant', '已'+word*40+'(SVG)')
    assert perf_counter()-t < .2, word
for text in ('邮件'+'给'*40+'(', '发布'+'到'*40+'(', '邮件'+'到发'*40+'('):
    t = perf_counter()
    classify('user', text)
    assert perf_counter()-t < .2, text
"""
        subprocess.run([sys.executable, '-B', '-X', 'utf8', '-c', probe],
                       cwd=Path(__file__).parent, check=True, timeout=5)

    def test_overlapping_words_keep_their_meanings(self):
        from statements import classify
        for text, op in (('应该是 SVG', 'want'), ('必须是 PNG', 'want'), ('只允许交一份 SVG', 'only'),
                         ('需要一份带标注的 PDF', 'want'), ('不要再交新的 SVG', 'drop'),
                         ('PDF 可以', 'want'), ('改成一份最终的 SVG', 'want'),
                         ('邮件给审稿人不要了', 'drop'), ('邮件到广州取消', 'drop'), ('邮件给导师请保留', 'want')):
            with self.subTest(text=text):
                self.assertEqual([o['op'] for o in classify('user', text)['ops']], [op])

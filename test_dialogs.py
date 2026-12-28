"""Every synthetic dialogue in benchmarks/dialogs.json, against what a reader takes from it.

'required' cases want one line per requirement and nothing else. 'must' cases are free language of another author: one line may carry
several requirements, 'may' names lines that are right but not needed, 'never' what must not be taken for a current requirement.
"""
import json
from pathlib import Path
import re

import memory
from test_p0_core import Core

CASES = json.loads((Path(__file__).parent/'benchmarks/dialogs.json').read_text('utf-8'))
# Where the draft still differs. Take an id out when it is solved. A new one is a regression.
OPEN = {
    'w/w16': '“请核对是否完成” is listed as a task of its own. The auditor counts it as a requirement too',
    'free/M17': 'the unit of a number is set in one clause and the number in another',
    'free/N21': '“边线也先藏起来” does not end “边界曲线先保留”',
    'free/O04': 'a threshold inside a description is changed later', 'free/S09': '“签条” is the “身份签” of the message before',
    'free/T11': 'one member of a list is withdrawn. The list stays with a note',
    'free/S30': 'the draft names the edge, not the word “余量” of the question', 'free/U20': 'the same with “偏移值”',
    'free/U11': 'an answer to a question the user asked himself keeps only its own words', 'free/U12': 'the same with “放外边就行”',
    # An order that is only listed among the sentences without a place: no verb it could be told by, or one nobody taught.
    **dict.fromkeys(['free/O39', 'free/U04', 'free/U24', 'free/U41'], 'not recognised as an order'),
    'free/U10': '“先留数字本身” is taken for a task',
    # A remark or a heading that is listed as a requirement of its own.
    **dict.fromkeys(['free/D14', 'free/G10', 'free/M21', 'free/N28', 'free/S11', 'free/S12'], 'one line too many'),
}


class Dialogs(Core):
    def lines(self, case):
        sid, start = 'codex:'+case['id'], 1_760_000_000_000
        talks = [(sid, case['turns'], start), *((f'{sid}/{k}', turns, start+case.get('later', 1_200_000)) for k, turns in enumerate(case.get('other', [])))]
        for name, turns, at in talks:
            rows = [(str(i), role, text, at+i*20_000) for i, (role, text) in enumerate(turns)]
            memory.store_external(self.db, 'codex://'+name, 'v1', name, 'E:/合成/'+case['id'], '合成', rows[-1][3], rows)
        sections = self.op('handoff', sessions=[sid], query='', mode='brief')['sections']
        return [[i['text'] for i in sections[name] if i['checked']] for name in ('current', 'next')]

    def wrong(self, case):
        current, following = self.lines(case)
        fits = lambda parts, text: all(re.search(p, text) for p in parts)
        if 'must' in case:
            return dict(missing=[m for m in case['must'] if not any(fits(m, t) for t in current)],
                        extra=[t for t in current if not any(fits(m, t) for m in case['must']+case['may'])],
                        outdated=[t for t in current for p in case['never'] if re.search(p, t)])
        left, missing = list(current), []
        for parts in case['required']:
            hit = next((t for t in left if fits(parts, t)), None)
            missing += [parts] if hit is None else []
            left.remove(hit) if hit is not None else None
        return dict(missing=missing, extra=left, outdated=[t for t in current for p in case['forbidden'] if re.search(p, t)]
                    +[t for t in following for p in case['forbidden_next'] if re.search(p, t)])

    def test_the_draft_says_what_a_reader_would_say(self):
        found = {case['id']: wrong for case in CASES if any((wrong := self.wrong(case)).values())}
        self.assertEqual({k: v for k, v in found.items() if k not in OPEN}, {}, 'worse than before')
        self.assertEqual(set(OPEN)-set(found), set(), 'solved, take it out of OPEN')

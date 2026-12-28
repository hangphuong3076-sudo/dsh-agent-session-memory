"""The panel in a real browser against the invented backend of scripts/preview.py.

Skipped with the concrete missing item when Playwright, Chrome or the React UMD files are missing.
ASM_PLAYWRIGHT=<site-packages> points at the optional Playwright install (there is no fixed user-directory default);
ASM_CHROME=<chrome.exe> and ASM_REACT_UMD=<folder> override the browser and React build; ASM_UI_SHOTS=<folder> keeps screenshots.
"""
import os
from pathlib import Path
import re
import sys
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT/'scripts'))
import preview  # noqa: E402
sys.path.pop(0)

def chrome_path():
    if os.getenv('ASM_CHROME'):
        return Path(os.environ['ASM_CHROME'])
    if sys.platform == 'win32':
        candidates = ['C:/Program Files/Google/Chrome/Application/chrome.exe',
                      'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe']
    elif sys.platform == 'darwin':
        candidates = ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                      '/Applications/Chromium.app/Contents/MacOS/Chromium']
    else:
        candidates = ['/usr/bin/google-chrome', '/usr/bin/google-chrome-stable', '/usr/bin/chromium',
                      '/usr/bin/chromium-browser']
    return next((Path(item) for item in candidates if Path(item).is_file()), Path(candidates[0]))


CHROME = chrome_path()
PACKAGES = os.getenv('ASM_PLAYWRIGHT') or ''
SHOTS = os.getenv('ASM_UI_SHOTS')
QUESTION = '最后要交什么格式'


def driver():
    # The runner hides user packages. Only an explicitly selected Playwright folder may be added, and only
    # while this driver is imported. No path below a fixed user directory is consulted.
    added = bool(PACKAGES) and PACKAGES not in sys.path
    if added:
        sys.path.append(PACKAGES)
    try:
        from playwright.sync_api import sync_playwright
        return sync_playwright
    except ImportError:
        return None
    finally:
        if added:
            sys.path.remove(PACKAGES)


def requirements():
    missing = []
    if not CHROME.is_file():
        missing.append('找不到 Chrome（设置 ASM_CHROME）')
    absent = [name for name in preview.SCRIPTS if not (preview.REACT/name).is_file()]
    if absent:
        missing.append('React UMD 缺失：' + '、'.join(absent) + '（设置 ASM_REACT_UMD，当前 ' + str(preview.REACT) + '）')
    found = driver()
    if not found:
        missing.append('Playwright 不可导入（设置 ASM_PLAYWRIGHT 指向含 playwright 的 site-packages）')
    return found, '；'.join(missing)


DRIVER, SKIP_REASON = requirements()


@unittest.skipUnless(DRIVER, '浏览器测试跳过：' + (SKIP_REASON or '可选的浏览器依赖不可用'))
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.react = preview.react_files()
        cls.driver = DRIVER().start()
        cls.addClassCleanup(cls.driver.stop)
        cls.browser = cls.driver.chromium.launch(executable_path=str(CHROME), headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.fixture = preview.Fixture(pace=.12)
        self.server, self.url = preview.serve(self.fixture, self.react)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.problems, self.foreign, self.expected = [], [], ()

    def tearDown(self):
        self.assertEqual([p for p in self.problems if not any(e in p for e in self.expected)], [], self.fixture.failures)
        self.assertEqual(self.foreign, [])

    def page(self, width=1280, height=900, dpr=1.0, **query):
        rail = query.get('host') == 'rail'
        context = self.browser.new_context(viewport=dict(width=max(width, 1000) if rail else width, height=height),
                                           device_scale_factor=dpr, locale='zh-CN',
                                           permissions=['clipboard-read', 'clipboard-write'])
        self.addCleanup(context.close)

        def only_local(route):
            if route.request.url.startswith(self.url):
                return route.continue_()
            self.foreign.append(route.request.url)
            route.abort()
        context.route('**/*', only_local)
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on('console', lambda m: self.problems.append(m.text) if m.type in ('error', 'warning') else None)
        page.on('pageerror', lambda e: self.problems.append(str(e)))
        page.goto(self.url+'?'+'&'.join(f'{k}={v}' for k, v in dict(query, width=width).items()))
        page.locator('.finder').wait_for()
        self.manage_page = page
        return page

    def search(self, page, text):
        before = len(self.asked('pair_search'))
        page.locator('.finder input[type=search]').first.fill(text)
        page.keyboard.press('Enter')
        page.locator('[data-key=results]').wait_for()
        self.wait_for_call(page, 'pair_search', before+1)
        page.locator('.results.pending').wait_for(state='detached')

    def reopen(self, page):
        page.evaluate('preview.unmount()')
        page.locator('#slot .asm').wait_for(state='detached')
        page.evaluate('preview.mount()')
        page.locator('#slot .asm').wait_for()

    def asked(self, op):
        return [args for args in self.fixture.log if args['op'] == op]

    def wait_for_call(self, page, op, count):
        end = time.time()+8
        while time.time()<end:
            calls=self.asked(op)
            if len(calls)>=count:
                return calls[-1]
            page.wait_for_timeout(25)
        self.fail(f'等待 {op} 第 {count} 次请求超时')

    def scroll(self, page, to=None):
        if to is not None:
            page.locator('.asm').evaluate('(e,to)=>{e.scrollTop=to}', to)
        return page.locator('.asm').evaluate('e=>e.scrollTop')

    def press(self, page, button):
        """Open something from the keyboard without the scrolling a scripted click would add. Returns the position."""
        button.scroll_into_view_if_needed()
        button.evaluate('e=>e.focus({preventScroll:true})')
        before = self.scroll(page)
        page.keyboard.press('Enter')
        return before

    def clipboard(self, page):
        return page.evaluate('navigator.clipboard.readText()').replace('\r\n', '\n')

    def shot(self, page, name):
        if SHOTS:
            Path(SHOTS).mkdir(parents=True, exist_ok=True)
            page.locator('.asm').screenshot(path=str(Path(SHOTS)/f'{name}.png'), animations='disabled')

    def screen_shot(self, page, name):
        if SHOTS:
            Path(SHOTS).mkdir(parents=True, exist_ok=True)
            page.locator('.asm').screenshot(path=str(Path(SHOTS)/f'{name}.png'), animations='disabled')

    def settings(self, page):
        toggle = page.locator('[data-key=settings]')
        if toggle.get_attribute('aria-expanded') != 'true':
            toggle.click()

    def choose(self, page, label, text):
        toggle = page.locator('[data-key=filters]')
        if toggle.count() and toggle.get_attribute('aria-expanded') != 'true':
            toggle.click()
        box = page.locator(f'.finder select[aria-label={label}]')
        box.select_option(value=next(o['value'] for o in box.locator('option').evaluate_all('list=>list.map(o=>({value:o.value,text:o.text}))') if text in o['text']))


class SearchStates(Browser):
    def test_first_start_builds_the_index_and_fills_in_the_answer(self):
        self.fixture.empty()
        self.fixture.pace = .3
        page = self.page()
        page.get_by_text('还没有读取过会话记录').wait_for()
        self.search(page, QUESTION)
        card = page.locator('.empty[data-status]')
        self.assertEqual(card.get_attribute('data-status'), 'not_built')
        self.assertIn('读取全程在本机完成，读完后这次搜索会自动补上结果。', card.inner_text())
        self.assertTrue(card.get_by_role('button', name='现在读取').is_visible())
        self.shot(page, 'empty-not-built')
        card.get_by_role('button', name='现在读取').click()
        page.get_by_role('heading', name='正在更新，结果会自动补上').wait_for()
        page.locator('[data-key=coverage]', has_text=re.compile(r'正在读取 Codex \d+/12')).wait_for()
        self.shot(page, 'empty-updating')
        page.locator('.result-card').first.wait_for()
        page.locator('[data-key=coverage]').wait_for()
        self.assertEqual(len(self.asked('manual_refresh')), 1)
        self.assertEqual({a['query'] for a in self.asked('pair_search')}, {QUESTION})

    def test_missing_sources_and_no_match_are_different_answers(self):
        self.fixture.sources['codex'].update(state='failed', note='目录没有读取权限，保留上次内容')
        self.fixture.sources['kimi'].update(state='partial', note='1 份会话正在写入')
        page = self.page()
        page.get_by_role('button', name='看原因').click()
        self.assertIn('目录没有读取权限', page.locator('.plain').first.inner_text())
        self.assertIn('上次读到', page.locator('.plain').inner_text())
        self.search(page, '查无此词甲乙')
        card = page.locator('.empty[data-status]')
        self.assertEqual(card.get_attribute('data-status'), 'partial')
        self.assertIn('Codex', page.locator('.plain').first.inner_text())
        self.assertIn('Codex', card.locator('.plain').inner_text())
        self.assertTrue(card.get_by_role('button', name='重试').is_visible())
        self.shot(page, 'empty-partial')
        for key in ('codex', 'kimi'):
            self.fixture.sources[key].update(state='ok', note='')
        self.fixture.semantic_error = '未找到本地模型'
        self.choose(page, '时间', '近 7 天')
        page.locator('.empty[data-status=no_matches]').wait_for()
        self.assertIn('没有找到「查无此词甲乙」', card.inner_text())
        summary=page.locator('[data-key=results]')
        self.assertEqual(summary.locator('strong').count(),0)
        self.assertEqual(summary.get_by_role('button',name='清除').count(),1)
        self.assertIn('未找到本地模型', summary.get_attribute('title'))
        self.assertEqual(page.get_by_text('本次使用关键词检索 · 未找到本地模型').count(), 0)
        self.shot(page, 'empty-no-matches')
        card.get_by_role('button', name='清除筛选').click()
        page.locator('.chip').wait_for(state='detached')
        self.assertEqual(self.asked('pair_search')[-1]['scope'], {})

    def test_index_update_refreshes_the_same_query_in_place(self):
        page = self.page()
        self.search(page, '样品')
        page.locator('.result-card').nth(3).get_by_role('button', name='更多').click()
        page.locator('.result-card').nth(3).get_by_role('button', name='按段浏览').click()
        page.locator('.passage input').first.check()
        page.locator('.result-card input[type=checkbox]').nth(1).check()
        page.locator('.finder input[type=search]').first.fill('正在输入的下一个问题')
        before = self.scroll(page, 420)
        page.evaluate('''()=>{window.seen=[];new MutationObserver(()=>{
            if(document.querySelector('.skeleton,.results.pending')) window.seen.push(document.querySelector('.skeleton')?'skeleton':'pending')
        }).observe(document.querySelector('.asm'),{subtree:true,childList:true,attributes:true})}''')
        self.fixture.running = dict(kind='nightly', phase='scan', source='codex', done=12, total=40, started=1)
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        page.wait_for_timeout(1600)
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        page.locator('[data-key=coverage]', has_text='正在读取 Codex 12/40').wait_for()
        self.fixture.add('codex:fresh', 'E:/课题/新批次', '样品新增记录', [('user', '样品 样品 新增一条。')], 90)
        self.fixture.changed()
        page.get_by_text('19 个会话').first.wait_for()
        self.fixture.running = None
        page.locator('[data-key=coverage]').wait_for()
        page.locator('[data-key=coverage]', has_text='正在读取').wait_for(state='detached')
        self.assertEqual(self.scroll(page), before)
        self.assertEqual(page.evaluate('window.seen'), [])
        self.assertTrue(page.locator('.passage input').first.is_checked())
        self.assertTrue(page.locator('.result-card input[type=checkbox]').nth(1).is_checked())
        self.assertEqual(page.locator('.finder input[type=search]').first.input_value(), '正在输入的下一个问题')
        self.assertEqual({a['query'] for a in self.asked('pair_search')}, {'样品'})
        # Nothing keeps asking once the panel is gone.
        self.fixture.running = dict(kind='manual', phase='scan', source='codex', done=1, total=2, started=1)
        page.evaluate('preview.unmount()')
        page.wait_for_timeout(300)
        count = len(self.fixture.log)
        page.wait_for_timeout(2000)
        self.assertEqual(len(self.fixture.log), count)

    def test_refresh_during_an_update_joins_it(self):
        self.fixture.running = dict(kind='nightly', phase='vectors', source='', done=3, total=9, started=1)
        page = self.page()
        page.locator('[data-key=coverage]', has_text='正在读取 语义索引 3/9').wait_for()
        self.settings(page)
        page.get_by_role('button', name='刷新').click()
        page.get_by_text('已有一次更新在进行').wait_for()
        self.fixture.running = None
        page.get_by_text('更新已完成').wait_for()
        self.assertEqual(page.locator('[role=alert]').count(), 0)

    def test_a_hidden_panel_does_not_poll(self):
        self.fixture.running = dict(kind='manual', phase='scan', source='codex', done=1, total=2, started=1)
        page = self.page()
        page.locator('[data-key=coverage]', has_text='正在读取').wait_for()
        page.evaluate("document.querySelector('.frame').style.display='none'")
        page.wait_for_timeout(300)
        count = len(self.fixture.log)
        page.wait_for_timeout(3300)
        self.assertEqual(len(self.fixture.log), count)
        page.evaluate("document.querySelector('.frame').style.display=''")
        page.wait_for_timeout(1700)
        self.assertGreater(len(self.fixture.log), count)

    def test_an_unreachable_service_is_explained_and_can_be_retried(self):
        self.expected = ('ERR_FAILED',)
        page = self.page()
        page.route('**'+preview.API, lambda route: route.abort())
        page.locator('.finder input[type=search]').first.fill('样品')
        page.keyboard.press('Enter')
        self.assertEqual(page.get_by_role('alert').inner_text(), '连接不上本机服务，请稍后重试。')
        page.unroute('**'+preview.API)
        self.search(page, '样品')
        self.assertEqual(page.get_by_role('alert').count(), 0)

    def test_newer_search_replaces_a_running_one(self):
        self.fixture.gates['pair_search'] = lambda args: time.sleep(1.2 if args['query'] == '样品' else 0)
        page = self.page()
        box = page.locator('.finder input[type=search]').first
        box.fill('样品')
        page.keyboard.press('Enter')
        page.locator('.skeleton').first.wait_for()
        self.assertTrue(box.is_enabled() and page.get_by_role('button', name='搜索').is_enabled())
        self.search(page, QUESTION)
        page.wait_for_timeout(1500)
        self.assertEqual(self.asked('pair_search')[-1]['query'], QUESTION)
        self.assertIn('成图修订', page.locator('.result-card').first.inner_text())
        self.assertEqual(page.locator('.skeleton').count(), 0)


class FiltersAndPositions(Browser):
    def test_filters_become_the_scope_and_removable_chips(self):
        page = self.page()
        self.search(page, QUESTION)
        page.locator('[data-key=filters]').click()
        options = page.locator('.finder select[aria-label=项目] option').all_inner_texts()
        self.assertEqual(len([o for o in options if o.startswith('钙钛矿成图')]), 2)
        self.assertTrue(any(preview.SAME_NAME in o for o in options))
        self.choose(page, '来源', 'Codex')
        page.get_by_text('找到 1 个会话').wait_for()
        self.choose(page, '来源', 'Claude Code')
        page.get_by_text('找到 2 个会话').wait_for()
        self.assertEqual(self.asked('pair_search')[-1]['scope'], {'frameworks': ['claude', 'codex']})
        card = next((item for item in page.locator('.results .result-card').all()
                     if item.locator('.project-name').get_attribute('title') == preview.MINE), None)
        self.assertIsNotNone(card)
        card.get_by_role('button', name='更多').click()
        card.get_by_role('button', name='只看此项目').click()
        page.get_by_text('找到 1 个会话').wait_for()
        self.assertEqual(self.asked('pair_search')[-1]['scope']['groups'], [preview.group_of(preview.MINE, '')])
        page.get_by_role('button', name='移除筛选 Claude Code').click()
        page.get_by_role('button', name='移除筛选 Codex').click()
        page.get_by_text('找到 2 个会话').wait_for()
        self.choose(page, '时间', '近 7 天')
        page.get_by_role('button', name='移除筛选 近 7 天').wait_for()
        since = self.asked('pair_search')[-1]['scope']['since']
        self.assertEqual((since+8*3600000) % preview.DAY, 0)
        self.assertEqual(6, (int(time.time()*1000)+8*3600000)//preview.DAY-(since+8*3600000)//preview.DAY)
        self.choose(page, '时间', '自定义日期')
        page.locator('input[type=date]').nth(0).fill('2026-12-20')
        page.locator('input[type=date]').nth(1).fill('2026-12-01')
        page.get_by_role('button', name='移除筛选 12/01 – 12/20').wait_for()
        page.wait_for_timeout(200)
        scope = self.asked('pair_search')[-1]['scope']
        self.assertEqual(scope['until']-scope['since'], 20*preview.DAY-1)
        self.shot(page, 'filters')
        # The same filters limit the candidates of a comparison and the draft.
        page.locator('.tabs').get_by_role('button', name='比较').click()
        self.assertEqual(page.locator('.chip').count(), 2)

    def test_title_match_opens_the_session_and_never_a_quote(self):
        page = self.page()
        self.search(page, '蓝铜光谱')
        page.locator('.result-card').get_by_role('button', name='看原话').click()
        self.assertEqual(page.locator('h1 mark').inner_text(), '蓝铜光谱')
        page.get_by_text('这次命中的是会话标题').wait_for()
        self.assertEqual(self.asked('evidence'), [])
        page.get_by_role('button', name='← 返回').click()
        page.locator('.result-card').get_by_role('button', name='更多').click()
        page.get_by_role('button', name='所有出现的位置').click()
        page.locator('.passage-row', has_text='工作目录').click()
        self.assertEqual(page.locator('header small mark').inner_text(), '蓝铜光谱')
        self.assertEqual(self.asked('evidence'), [])

    def test_quotes_are_marked_at_their_own_position(self):
        text = '🙂🙂开头。'+'重复短语。'*3+'唯一句子🚀在这里。'+'尾部👩‍🔬'*3000+'重复短语。'
        item = self.fixture.add('kimi:emoji', preview.MINE, '表情与长文', [('user', text), ('assistant', '收到。')], 1)
        message = item['messages'][0]
        page = self.page()
        self.search(page, '重复短语')
        page.locator('.result-card').get_by_role('button', name='更多').click()
        page.get_by_role('button', name='所有出现的位置').click()
        starts = [m.start() for m in re.finditer('重复短语', text)]
        for row, start in ((1, starts[1]), (3, starts[3])):
            page.locator('.passage-row').nth(row).click()
            page.locator('pre mark').wait_for()
            before = page.locator('pre:has(mark)').evaluate('e=>[...e.firstChild.textContent].length')
            self.assertEqual((before, page.locator('pre mark').inner_text()), (start, '重复短语'))
            box, root = page.locator('pre mark').bounding_box(), page.locator('.asm').bounding_box()
            self.assertTrue(root['y'] < box['y'] < root['y']+root['height'])
            page.get_by_role('button', name='← 返回').click()
        message['text'] = '前面多了一句🚀。唯一句子🚀在这里。'
        self.fixture.changed()
        self.search(page, '唯一句子')
        message['text'] = '又改了开头。'+message['text']
        page.get_by_role('button', name='看原话').click()
        page.get_by_text('已标出它现在的位置').wait_for()
        self.assertEqual(page.locator('pre mark').inner_text(), '前面多了一句🚀。唯一句子🚀在这里。')
        page.get_by_role('button', name='← 返回').click()
        message['text'] = '完全不同的内容。'
        self.fixture.changed()
        page.get_by_role('button', name='看原话').click()
        page.get_by_text('已经找不到当时的原话').wait_for()
        self.assertEqual(page.locator('pre mark').count(), 0)
        self.assertIn('唯一句子🚀在这里', page.locator('.quote').inner_text())
        self.assertEqual(page.locator('pre').first.inner_text(), '完全不同的内容。')
        self.shot(page, 'evidence-changed')

    def test_missing_evidence_says_what_is_gone(self):
        page = self.page()
        self.search(page, QUESTION)
        gone = self.fixture.session('codex:new')
        gone['messages'].pop(0)
        page.get_by_role('button', name='看原话').first.click()
        page.get_by_text('这条消息已被删除或改写').wait_for()
        self.assertIn('改为只交可编辑 SVG', page.locator('.quote').inner_text())
        page.get_by_role('button', name='打开所在会话').click()
        page.get_by_text('明白，后续只导出可编辑 SVG。').wait_for()
        for _ in range(2):
            page.get_by_role('button', name='← 返回').click()
        self.fixture.sessions.remove(gone)
        self.fixture.changed()
        self.reopen(page)
        page.get_by_text('找到 3 个会话').wait_for()
        self.assertNotIn('成图修订', page.locator('.results').inner_text())

    def test_links_in_old_messages_never_replace_the_page(self):
        self.fixture.add('kimi:links', preview.MINE, '带链接的会话', [('user', '参考 [模板](./template.md) 和 [指南](https://example.org/guide)。')], 1)
        page = self.page()
        page.evaluate('()=>{window.opened=[];window.open=(...args)=>{window.opened.push(args[0])}}')
        self.search(page, '指南')
        page.locator('.result-card .title').click()
        for name in ('模板', '指南'):
            page.get_by_role('link', name=name).click()
        self.assertEqual((page.url.split('?')[0], page.evaluate('window.opened')), (self.url, ['https://example.org/guide']))

    def test_session_opens_at_the_message(self):
        page = self.page(height=700)
        self.search(page, '17')
        page.get_by_role('button', name='看原话').first.click()
        page.get_by_role('button', name='打开所在会话').click()
        page.locator('.turn.focus').wait_for()
        self.assertIn('第 17 组拟合完成', page.locator('.turn.focus').inner_text())
        self.assertIn('第 2 页', page.locator('footer').last.inner_text())
        box, root = page.locator('.turn.focus').bounding_box(), page.locator('.asm').bounding_box()
        self.assertTrue(root['y']+90 < box['y'] < root['y']+root['height']-40)
        self.assertEqual([a.get('offset') for a in self.asked('transcript')], [None])
        # While the next transcript is being fetched the old rows must keep their own numbers.
        release=threading.Event()
        self.addCleanup(release.set)
        self.fixture.gates['transcript']=lambda args: release.wait(5)
        page.get_by_role('button', name='下一页').last.click()
        self.wait_for_call(page,'transcript',2)
        try:
            self.assertRegex(page.locator('.turn-label').first.inner_text(),r'^21 · ')
            self.assertIn('第 2 页',page.locator('footer').last.inner_text())
        finally:
            release.set()
        page.locator('.turn-label').filter(has_text=re.compile(r'^41 · ')).wait_for()
        self.assertGreater(page.locator('.turn').first.bounding_box()['y'], root['y']+60)
        self.shot(page, 'reader')


class Selection(Browser):
    def test_brief_card_reader_basket_and_clipboard_fallback(self):
        fake='sk-test-1234567890abcdefABCDEF123456'
        self.fixture.add('codex:alpha',preview.MINE,'小结甲 '+fake,[('user','小结入口测试一')],0)
        self.fixture.add('codex:beta',preview.MINE,'小结乙',[('user','小结入口测试二')],0)
        self.fixture.changed()
        page=self.page(462,host='rail')
        self.search(page,'小结入口测试')
        alpha=page.locator('.result-card',has_text='小结甲').first
        alpha.get_by_role('button',name='更多').click()
        alpha.get_by_role('button',name='让 AI 总结').click()
        page.wait_for_function('preview.drafts.length === 1')
        alpha.locator('[data-key^="title:"]').first.click()
        page.get_by_role('button',name='让 AI 总结').click()
        page.wait_for_function('preview.drafts.length === 2')
        page.get_by_role('button',name='← 返回').click()
        for title in ('小结甲','小结乙'):
            page.locator('.result-card',has_text=title).first.get_by_role('checkbox').first.check()
        page.locator('[data-key="draft:basket"]').click()
        page.get_by_role('button',name='让 AI 总结').click()
        page.wait_for_function('preview.drafts.length === 3')
        prompts=page.evaluate('preview.drafts.map(d=>d.prompt)')
        for i,prompt in enumerate(prompts):
            self.assertIn('session-brief',prompt)
            self.assertIn('session=codex:alpha',prompt)
            self.assertNotIn(fake,prompt)
            self.assertIn('‹已脱敏›',prompt)
            self.assertEqual('session=codex:beta' in prompt,i==2)
        other=self.page(462,host='rail',draft='0')
        self.search(other,'小结入口测试')
        card=other.locator('.result-card',has_text='小结甲').first
        card.get_by_role('button',name='更多').click()
        card.get_by_role('button',name='让 AI 总结').click()
        card.get_by_text('已复制总结请求',exact=False).wait_for()
        self.assertEqual(self.clipboard(other),prompts[0])

    def test_secret_original_stays_visible_but_clipboard_and_direct_prompt_are_masked(self):
        fake = 'sk-test-1234567890abcdefABCDEF123456'
        self.fixture.add('codex:private', preview.MINE, '试验用 ' + fake,
                         [('user', '试验用 ' + fake + '。')], 0)
        self.fixture.changed()
        page = self.page(462, host='rail')
        self.search(page, '试验用')
        card = page.locator('.result-card').first
        card.get_by_role('button', name='看原话').click()
        self.assertIn(fake, page.locator('.asm pre').last.inner_text())
        page.get_by_role('button', name='复制原话').click()
        page.get_by_text('已复制这段原话').wait_for()
        self.assertNotIn(fake, self.clipboard(page))
        self.assertIn('‹已脱敏›', self.clipboard(page))
        page.get_by_role('button', name='← 返回').click()
        card.get_by_role('button', name='接着聊').click()
        page.get_by_role('button', name='让 AI 直接读这个会话').click()
        page.locator('.empty [role=status]').wait_for()
        prompt = page.evaluate('preview.drafts.at(-1).prompt')
        self.assertNotIn(fake, prompt)
        self.assertIn('‹已脱敏›', prompt)

    def test_passages_from_pages_and_sessions_keep_their_order(self):
        page = self.page()
        self.search(page, '半高宽')
        page.locator('.result-card').first.get_by_role('button', name='更多').click()
        page.get_by_role('button', name='按段浏览').first.click()
        page.get_by_label('分段排序').select_option('original')
        page.get_by_text('第 1 条发言').first.wait_for()
        page.get_by_role('button', name='下一页').first.click()
        page.locator('.passage').first.wait_for()
        later = page.locator('.passage', has_text='第 2 组样品的半高宽偏大').locator('input')
        later.check()
        page.get_by_role('button', name='上一页').first.click()
        page.locator('.passage', has_text='保留原始数据').locator('input').check()
        page.get_by_text('已选 2 段原话').wait_for()
        self.search(page, QUESTION)
        card = next((item for item in page.locator('.results .result-card', has_text='成图初版').all()
                     if item.locator('.project-name').get_attribute('title') == preview.MINE), None)
        self.assertIsNotNone(card)
        card.get_by_role('button', name='看原话').click()
        page.get_by_role('button', name='加入交接').click()
        page.get_by_role('button', name='← 返回').click()
        page.locator('.result-card input[type=checkbox]').nth(0).check()
        page.get_by_text('已选 1 个会话 · 3 段原话').wait_for()
        self.assertTrue(page.locator('.basket').get_by_role('button', name='比较').is_disabled())
        page.get_by_role('button', name='复制原话').click()
        page.get_by_text('已复制 3 段原话').wait_for()
        text = self.clipboard(page)
        self.assertLess(text.index('保留原始数据'), text.index('第 2 组样品的半高宽偏大'))
        self.assertLess(text.index('第 2 组样品'), text.index('先导出 PNG'))
        self.assertEqual(text.count('\n会话 ')+text.count('# '), 4)
        page.locator('.basket .grow').click()
        page.get_by_role('button', name='移除 这段原话').first.click()
        page.get_by_text('已选 1 个会话 · 2 段原话').wait_for()
        page.get_by_role('button', name='清空').click()
        page.locator('.basket').wait_for(state='detached')

    def test_return_keeps_page_scroll_rows_checks_and_focus(self):
        page = self.page(height=700)
        self.search(page, '样品')
        page.get_by_role('button', name='下一页').click()
        page.get_by_text('第 2 页').wait_for()
        card = page.locator('.result-card').nth(1)
        card.locator('input[type=checkbox]').check()
        card.get_by_role('button', name='更多').click()
        card.get_by_role('button', name='所有出现的位置').click()
        card.locator('.passage-row').first.wait_for()
        before = self.press(page, card.get_by_role('button', name='看原话'))
        self.assertGreater(before, 100)
        page.locator('pre mark').wait_for()
        self.assertEqual(page.evaluate('document.activeElement.textContent'), '← 返回')
        page.get_by_role('button', name='打开所在会话').click()
        page.locator('.turn').first.wait_for()
        page.keyboard.press('Enter')
        page.locator('pre mark').wait_for()
        self.assertEqual(page.evaluate('document.activeElement.textContent'), '打开所在会话')
        page.get_by_role('button', name='← 返回').click()
        page.get_by_text('第 2 页').wait_for()
        self.assertEqual(self.scroll(page), before)
        self.assertEqual(page.evaluate('document.activeElement.textContent'), '看原话')
        self.assertTrue(card.locator('input[type=checkbox]').is_checked() and card.locator('.passage-row').first.is_visible())
        # Closing the panel and opening it again in the same run brings all of it back.
        self.reopen(page)
        page.get_by_text('第 2 页').wait_for()
        self.assertEqual(self.scroll(page), before)
        self.assertTrue(card.locator('.passage-row').first.is_visible())
        self.assertTrue(page.get_by_text('已选 1 个会话').is_visible())
        page.locator('.tabs').get_by_role('button', name='项目').click()
        page.locator('.tabs').get_by_role('button', name='找会话').click()
        self.assertEqual(self.scroll(page), before)

    def test_rail_forgets_everything_with_its_project(self):
        self.expected = ('ERR_ABORTED',)
        page = self.page(360, host='rail')
        aborted = []
        page.on('requestfailed', lambda r: aborted.append(r.post_data_json))
        current = page.locator('[data-key=project-scope]').get_by_role('button', name='当前项目')
        self.assertEqual(current.get_attribute('aria-pressed'), 'true')
        self.assertEqual(page.get_by_role('button', name=re.compile('移除筛选.*钙钛矿成图')).count(), 0)
        self.search(page, QUESTION)
        self.assertEqual(self.asked('pair_search')[-1]['scope'], {'cwd': [preview.MINE]})
        self.assertEqual(page.locator('.result-card').count(), 2)
        page.locator('.result-card input[type=checkbox]').first.check()
        self.fixture.gates['pair_search'] = lambda args: time.sleep(1)
        page.locator('.finder input[type=search]').first.fill('样品')
        page.keyboard.press('Enter')
        page.locator('.results.pending').wait_for()
        recent_before = len(self.asked('recent'))
        page.evaluate("preview.mount({project:{cwd:'E:/课题/蓝铜光谱',label:'蓝铜光谱'}})")
        self.wait_for_call(page, 'recent', recent_before+1)
        self.assertEqual(page.locator('.finder input[type=search]').first.input_value(), '')
        self.assertEqual(self.asked('recent')[-1]['scope'], {'cwd':['E:/课题/蓝铜光谱']})
        self.assertEqual(page.locator('.basket,.results').count(), 0)
        recent = page.locator('.recent .result-card')
        recent.first.wait_for()
        self.assertEqual(recent.count(), 1)
        self.assertIn('蓝铜光谱 归档', recent.inner_text())
        self.assertNotIn('成图修订', recent.inner_text())
        page.wait_for_timeout(1200)
        self.assertEqual(page.locator('.results').count(), 0)
        self.assertIn('样品', [body.get('query') for body in aborted])
        self.reopen(page)
        page.locator('.finder').wait_for()
        self.assertEqual(page.locator('.basket,.results').count(), 0)
        self.assertIn('蓝铜光谱 归档', page.locator('.recent .result-card').first.inner_text())

    def test_two_panels_do_not_share_anything_visible(self):
        page = self.page(360, 360, host='rail')
        page.evaluate('''()=>{const box=document.createElement('div');box.id='second';box.style.cssText='position:fixed;left:0;top:32px;bottom:0;width:360px;display:flex'
            document.body.append(box);ReactDOM.createRoot(box).render(React.createElement(preview.panel))}''')
        first, second = page.locator('#slot .asm'), page.locator('#second .asm')
        second.locator('.finder').wait_for()
        first.locator('.tabs button').first.focus()
        page.keyboard.press('/')
        self.assertTrue(first.locator('.finder input[type=search]').first.evaluate('e=>e===document.activeElement'))
        page.keyboard.type(QUESTION)
        page.keyboard.press('Enter')
        first.locator('.results .result-card').first.wait_for()
        second.locator('.recent .result-card').first.wait_for()
        self.assertEqual(second.locator('.results').count(), 0)
        self.assertEqual(second.locator('.finder input[type=search]').first.input_value(), '')
        second_top = second.evaluate('e=>{e.scrollTop=150;return e.scrollTop}')
        self.assertGreater(second_top, 0)
        first.get_by_role('button', name='看原话').first.click()
        first.locator('pre mark').wait_for()
        self.assertEqual((second.evaluate('e=>e.scrollTop'), second.locator('.finder').count()), (second_top, 1))


class Handoff(Browser):
    def draft(self, page):
        self.search(page, QUESTION)
        def card(title):
            return next((item for item in page.locator('.results .result-card', has_text=title).all()
                         if item.locator('.project-name').get_attribute('title') == preview.MINE), None)
        for title in ('成图修订', '成图初版'):
            item=card(title)
            self.assertIsNotNone(item, title)
            item.locator('input[type=checkbox]').check()
        page.locator('.basket').get_by_role('button', name='接着聊').click()
        page.locator('.preview').wait_for()

    def item(self, page, text):
        return page.locator('.item', has_text=text).first

    def test_checks_choices_copy_and_insert(self):
        page = self.page(height=1000)
        self.draft(page)
        self.assertEqual(sorted(self.asked('handoff')[-1]['sessions']), ['codex:new', 'kimi:old'])
        self.assertEqual({k: v for k, v in self.asked('handoff')[-1].items() if k in ('query', 'mode', 'exclude', 'decisions', 'extra', 'scope')},
                         dict(query=QUESTION, mode='brief', exclude=[], decisions={}, extra=[], scope={}))
        self.assertEqual({'用户原话', '用户提问', '助手建议', '工具记录'}, set(page.locator('.quote .category').all_inner_texts()))
        self.shot(page, 'handoff')
        box = self.item(page, '已写出 figure.svg').locator('input')
        self.fixture.gates['handoff'] = lambda args: time.sleep(.6 if len(args['exclude']) == 1 else 0)
        box.focus()
        page.keyboard.press('Space')
        self.assertTrue(page.get_by_role('button', name='复制').is_disabled())
        self.item(page, '向用户确认是否需要 PDF').locator('input').uncheck()
        page.get_by_text('已去掉 2 项').wait_for()
        page.wait_for_timeout(700)
        self.assertEqual(self.asked('handoff')[-1]['exclude'], ['h-0000000005', 'h-0000000006'])
        self.assertTrue(page.get_by_text('已去掉 2 项').is_visible())
        self.assertNotIn('figure.svg', page.locator('.preview').inner_text())
        box.evaluate('e=>e.focus({preventScroll:true})')
        before = self.scroll(page)
        page.keyboard.press('Space')
        page.get_by_text('已去掉 1 项').wait_for()
        self.assertTrue(box.evaluate('e=>e===document.activeElement'))
        self.assertEqual(self.scroll(page), before)
        # A step that only follows from an unchecked item leaves with it and cannot be kept on its own.
        step = self.item(page, '向用户确认是否需要 PDF').locator('input')
        step.check()
        asking = self.item(page, '是否也交 PDF').locator('input')
        asking.uncheck()
        page.wait_for_function("[...document.querySelectorAll('.item input:disabled')].length===1")
        self.assertEqual((step.is_checked(), step.is_disabled()), (False, True))
        asking.check()
        page.wait_for_function("![...document.querySelectorAll('.item input:disabled')].length")
        self.assertTrue(step.is_checked())
        page.get_by_role('button', name='确认', exact=True).click()
        self.item(page, '也交 PDF').wait_for()
        page.locator('.chosen', has_text='你的选择').wait_for()
        self.assertEqual(self.asked('handoff')[-1]['decisions'], {'h-0000000003': 'confirm'})
        self.assertEqual(page.get_by_role('button', name='确认', exact=True).get_attribute('aria-pressed'), 'true')
        self.assertEqual(page.evaluate('document.activeElement.textContent'), '确认')
        page.get_by_role('button', name='仍待确认').click()
        page.locator('.chosen', has_text='你的选择').wait_for(state='detached')
        page.get_by_text('冲突（1） · 需要你选择').click()
        page.get_by_role('button', name='以 B 为准').click()
        page.locator('.chosen', has_text='你的选择').wait_for()
        self.assertEqual(self.asked('handoff')[-1]['decisions'], {'h-0000000004': 'b'})
        page.get_by_role('button', name='完整').click()
        page.wait_for_function("document.querySelector('.preview').textContent.includes('已被替代的旧要求')")
        page.get_by_role('button', name='复制').click()
        page.get_by_text('已复制草稿全文').wait_for()
        self.assertEqual(self.clipboard(page), page.locator('.preview').text_content())
        self.assertTrue(page.get_by_text('由你检查后发送').is_visible())
        page.evaluate('()=>{preview.workspaces=[]}')
        page.get_by_role('button', name='放进聊天输入框').click()
        page.get_by_role('alert').get_by_text('还没有可用的工作区').wait_for()
        self.assertEqual(page.evaluate('preview.drafts'), [])
        page.evaluate('()=>{preview.workspaces=[{}]}')
        page.get_by_role('button', name='放进聊天输入框').click()
        page.get_by_text('正在新聊天里放入草稿，不会发送').wait_for()
        self.assertEqual(page.evaluate('preview.drafts.map(({prompt,whenDraftExists})=>[prompt,whenDraftExists])'), [[page.locator('.preview').text_content(), 'append']])
        self.shot(page, 'handoff-decided')
        # A quote opens its message and comes back to the same place.
        before = self.press(page, page.get_by_role('button', name='看原话').nth(2))
        page.locator('pre mark').wait_for()
        page.get_by_role('button', name='← 返回').click()
        page.locator('.preview').wait_for()
        self.assertEqual(self.scroll(page), before)
        self.assertEqual(page.get_by_role('button', name='以 B 为准').get_attribute('aria-pressed'), 'true')

    def test_rejecting_the_only_item_can_be_taken_back(self):
        page = self.page(320, host='rail')
        self.draft(page)
        page.get_by_label('草稿主题').fill('只剩一项')
        page.get_by_role('button', name='按主题更新').click()
        self.item(page, '只交可编辑 SVG').wait_for(state='detached')
        page.get_by_role('button', name='不采用').click()
        page.locator('.preview').wait_for(state='detached')
        self.assertTrue(page.get_by_text('不会写进草稿').is_visible())
        page.get_by_role('button', name='仍待确认').click()
        page.locator('.preview').wait_for()
        self.assertIn('是否也交 PDF', page.locator('.preview').inner_text())

    def test_projects_are_chosen_and_never_merged(self):
        page = self.page(draft=0)
        self.search(page, QUESTION)
        page.get_by_role('button', name='把这些结果带进聊天').click()
        page.get_by_role('heading', name='这些会话属于不同项目').wait_for()
        rows = page.locator('[role=radiogroup] label')
        self.assertTrue(any(preview.SAME_NAME in t for t in rows.all_inner_texts()))
        self.assertEqual(page.locator('.preview').count(), 0)
        self.shot(page, 'handoff-choose')
        rows.filter(has_text=preview.MINE).locator('input').check()
        page.locator('.preview').wait_for()
        self.assertEqual(self.asked('handoff')[-1]['scope'], {'groups': [preview.group_of(preview.MINE, '')]})
        self.assertEqual(page.get_by_role('button', name='放进聊天输入框').count(), 0)
        page.get_by_role('button', name='重新选择项目').click()
        rows.first.wait_for()

    def test_lost_references_and_refused_clipboard(self):
        page = self.page()
        page.evaluate("()=>{navigator.clipboard.writeText=()=>Promise.reject(new Error('denied'))}")
        self.search(page, QUESTION)
        page.locator('.result-card').first.get_by_role('button', name='更多').click()
        page.get_by_role('button', name='按段浏览').first.click()
        page.locator('.passage input').first.check()
        self.fixture.session('codex:new')['messages'][0]['text'] = '改写过的内容'
        self.fixture.changed()
        page.locator('.basket').get_by_role('button', name='接着聊').click()
        self.expected = ('503',)
        page.wait_for_timeout(300)
        self.fixture.session('codex:new')['messages'][0]['text'] = '改为只交可编辑 SVG，取消 PNG。'
        self.fixture.session('codex:new')['messages'][1]['text'] = '另一条也改了：明白，后续只导出可编辑 SVG。'
        page.get_by_role('button', name='重试').click()
        page.locator('.preview').wait_for()
        page.get_by_role('button', name='复制').click()
        area = page.get_by_label('要复制的文字')
        area.wait_for()
        self.assertEqual(area.input_value(), page.locator('.preview').text_content())
        self.assertEqual(area.evaluate('e=>e.selectionEnd-e.selectionStart'), area.evaluate('e=>e.value.length'))

    def test_stale_passage_is_listed(self):
        page = self.page()
        self.search(page, QUESTION)
        page.locator('.result-card', has_text='投稿要求').get_by_role('button', name='更多').click()
        page.locator('.result-card', has_text='投稿要求').get_by_role('button', name='按段浏览').click()
        page.locator('.passage input').last.check()
        page.locator('.result-card', has_text='成图修订').locator('input[type=checkbox]').first.check()
        self.fixture.sessions.remove(self.fixture.session('chatgpt:md-1'))
        page.locator('.basket').get_by_role('button', name='接着聊').click()
        page.get_by_text('1 条引用已失效，没有写进草稿').wait_for()
        self.assertIn('会话 投稿要求汇总（导出） 所在会话已不在索引中', page.locator('.note.caution').inner_text())
        page.locator('.note.caution').get_by_role('button', name='移除').click()
        page.locator('.note.caution').wait_for(state='detached')
        self.assertEqual(self.asked('handoff')[-1]['extra'], [])


class CompareSourcesDaily(Browser):
    def test_report_ledger_and_recent_chat_comparisons(self):
        pair = lambda chat, **more: dict(a='kimi:old', b='codex:new', query=QUESTION, chat=chat, created=self.fixture.now, titles=dict(a='成图初版', b='成图修订'),
                                         available=dict(a=True, b=True), **more)
        page = self.page()
        page.locator('.tabs').get_by_role('button', name='比较').click()
        page.get_by_role('button', name='打开最近一次聊天比较').click()
        page.get_by_text('还没有在聊天中完成的双会话比较').wait_for()
        self.fixture.pairs = [pair('chat-1'), dict(pair('chat-2'), a='kimi:gone', titles=dict(a='', b='成图修订'), available=dict(a=False, b=True))]
        page.get_by_role('button', name='打开最近一次聊天比较').click()
        rows = page.get_by_label('选择一次聊天比较').locator('li')
        self.assertIn('有一侧会话已不在索引中', rows.nth(1).inner_text())
        self.assertEqual(rows.nth(1).get_by_role('button').count(), 0)
        self.shot(page, 'compare-recent')
        rows.nth(0).get_by_role('button', name='打开这次比较').click()
        page.get_by_role('heading', name='当前 1 · 已被替代 1 · 待确认 1 · 冲突 1').wait_for()
        self.shot(page, 'compare-report')
        before = self.press(page, page.get_by_role('button', name='看 B 原话').first)
        page.locator('pre mark').wait_for()
        self.assertEqual(page.locator('pre mark').inner_text(), '改为只交可编辑 SVG，取消 PNG。')
        page.get_by_role('button', name='← 返回').click()
        page.get_by_role('heading', name='两段会话的比较').wait_for()
        self.assertEqual(self.scroll(page), before)
        page.get_by_role('button', name='接着聊').first.click()
        page.locator('.preview').wait_for()
        self.assertEqual({k: self.asked('handoff')[-1][k] for k in ('sessions', 'query')}, dict(sessions=['kimi:old', 'codex:new'], query=QUESTION))

    def test_paused_rail_can_read_without_reenabling_automatic_work(self):
        self.fixture.paused = True
        index = self.fixture.index
        self.fixture.index = lambda *a, **kw: dict(index(*a, **kw), paused=self.fixture.paused)
        self.fixture.sources['codex'].update(enabled=False)
        self.fixture.sources['trae'] = dict(source='trae', label='Trae CN', enabled=False, supported=False,
                                              state='unsupported', note='未接入其会话数据库', last_success=None)
        page = self.page(320, host='rail')
        page.locator('[data-key="pause-notice"]').wait_for()
        page.locator('.tabs').get_by_role('button', name='项目').click()
        page.get_by_text('装了，但暂时读不了（1）').click()
        # The native details toggle fires asynchronously; assert against the rendered expansion.
        page.get_by_text('未接入其会话数据库').first.wait_for(timeout=3000)
        self.assertIn('未接入其会话数据库', page.locator('.asm').inner_text())
        self.assertEqual(page.get_by_role('switch', name='读取 Trae CN').count(),0)
        row = page.locator('.source-row', has_text='Codex')
        start = time.monotonic()
        row.get_by_role('switch').check()
        row.get_by_text(re.compile('正在读取 [0-9]+/12')).wait_for()
        row.get_by_text(re.compile('已读取 · [1-9][0-9]* 个会话')).wait_for()
        self.assertLess(time.monotonic()-start,10)
        self.assertTrue(self.fixture.paused)
        self.shot(page,'manual-sources')
        page.locator('[data-key="resume-here"]').click()
        page.locator('[data-key="pause-notice"]').wait_for(state='detached')
        self.assertFalse(self.fixture.paused)
        # Let the post-resume refresh finish before closing Playwright's route callbacks.
        page.wait_for_load_state('networkidle',timeout=5000)
        self.assertTrue(row.get_by_role('switch').is_checked())

    def test_folder_is_indexed_without_a_manual_refresh(self):
        self.fixture.sources['codex'].update(state='failed', note='目录没有读取权限')
        page = self.page()
        page.locator('.tabs').get_by_role('button', name='项目').click()
        page.get_by_text('来源与读取状态').click()
        row = page.locator('.source-row', has_text='Codex')
        self.assertIn('没有读到', row.inner_text())
        self.assertIn('目录没有读取权限', row.inner_text())
        page.locator('.source-row', has_text='Kimi Code').get_by_role('switch').uncheck()
        self.settings(page)
        page.get_by_text('已关闭Kimi Code').wait_for()
        self.assertEqual(self.asked('set_source')[-1], dict(op='set_source', source='kimi', enabled=False))
        page.get_by_text('添加其他客户端的 Markdown 导出目录').click()
        page.get_by_label('客户端名称').fill('测试端')
        page.get_by_label('导出目录的完整路径').fill('E:/导出 目录/会话')
        page.get_by_role('button', name='关联目录').click()
        page.get_by_text('新关联的目录已读取，可以搜索了').wait_for()
        self.assertEqual(self.asked('sync')[-1], dict(op='sync', kind='register', folders=['E:/导出 目录/会话']))
        self.assertEqual(self.asked('manual_refresh'), [])
        folder = page.locator('.source-row', has_text='E:/导出 目录/会话')
        folder.get_by_text('1 份会话').wait_for()
        self.shot(page, 'sources')
        page.locator('.tabs').get_by_role('button', name='每日汇总').click()
        page.locator('.tabs').get_by_role('button', name='找会话').click()
        self.search(page, 'QX7731')
        self.assertEqual(page.locator('.result-card').count(), 1)
        page.locator('.tabs').get_by_role('button', name='项目').click()
        folder.get_by_role('button', name='取消关联').click()
        self.assertIn('磁盘上的文件不会改动', folder.inner_text())
        folder.get_by_role('button', name='确认取消关联').click()
        page.get_by_text('已取消关联，移除了 1 份文档的索引').wait_for()
        page.locator('.tabs').get_by_role('button', name='找会话').click()
        self.search(page, 'QX7731')
        page.locator('.empty[data-status]').wait_for()
        self.assertIn('已读取的来源里没有找到', page.locator('.empty[data-status]').inner_text())

    def test_rail_explains_which_sources_are_read(self):
        page = self.page(320, host='rail')
        page.locator('.tabs').get_by_role('button', name='项目').click()
        page.get_by_text('默认只读取玻尔会话，其他来源需要你开启').wait_for()
        page.get_by_role('button', name='全部项目').click()
        page.locator('.tabs').get_by_role('button', name='找会话').click()
        self.search(page, QUESTION)
        self.assertEqual(self.asked('pair_search')[-1]['scope'], {})
        self.assertEqual(page.locator('.result-card').count(), 4)

    def test_daily_report_and_removed_source(self):
        page = self.page()
        page.locator('.tabs').get_by_role('button', name='每日汇总').click()
        page.locator('.digest summary').first.click()
        page.get_by_text('历史快照（来源已移除）').wait_for()
        rows = page.locator('.digest .citation-row')
        self.assertEqual([r.get_by_role('button', name='看原话').count() for r in rows.all()], [1, 1, 0])
        rows.nth(1).get_by_role('button', name='看原话').click()
        self.assertEqual(page.locator('pre mark').inner_text(), '建议再加一个 PDF，方便投稿系统预览。')
        page.get_by_role('button', name='← 返回').click()
        self.assertTrue(rows.nth(1).is_visible())
        page.get_by_role('button', name='前一天').click()
        page.get_by_role('button', name='样品23').click()
        page.get_by_text('相关原文 · 1 条').wait_for()
        page.get_by_role('button', name='返回日报').click()
        page.locator('.digest').first.wait_for()

    def test_project_detail_and_classification(self):
        page = self.page()
        page.locator('.tabs').get_by_role('button', name='项目').click()
        page.locator('.project-row', has_text='批次1').first.click()
        page.get_by_label('分类名称').fill('退火实验')
        page.get_by_role('button', name='保存分类').click()
        page.get_by_text('已归类 · 退火实验').wait_for()
        page.locator('article .title').first.click()
        page.locator('.turn').first.wait_for()
        for _ in range(2):
            page.get_by_role('button', name='← 返回').click()
        page.get_by_text('已归类 / 退火实验').wait_for()


class Onboarding(Browser):
    def seed(self):
        for i in range(8):
            title = ('会话迁移计划 Phase 2 — 中英文混排 long title with several decisions and supporting notes'
                     if i == 0 else f'项目记录 {i+1:02d} · onboarding example')
            self.fixture.add(f'codex:onboarding-{i+1}', preview.MINE, title,
                             [('user', f'onboarding-marker {i+1}: 继续核对配置与兼容性，keep the existing workflow.'),
                              ('assistant', '已记录。')], i)
        self.fixture.changed()

    def test_default_recent_cards_fit_above_the_fold_and_include_preview(self):
        self.seed()
        page = self.page(462, 900, dpr=1.5, host='rail')
        cards = page.locator('.recent .result-card')
        cards.first.wait_for()
        self.assertGreaterEqual(len(self.fixture.sessions), 8)
        self.assertIn('onboarding-marker', cards.first.inner_text())
        self.assertEqual(self.asked('recent')[-1]['preview'], True)
        self.assertEqual(self.asked('recent')[-1]['limit'], 10)
        top, controls = page.evaluate('''()=>{
          const panel=document.querySelector('.asm'),card=panel.querySelector('.recent .result-card')
          const edge=card.getBoundingClientRect().top-panel.getBoundingClientRect().top
          const count=[...panel.querySelectorAll('button,input,select,[role=button]')].filter(e=>{
            const r=e.getBoundingClientRect(),s=getComputedStyle(e)
            return r.width&&r.height&&s.visibility!=='hidden'&&r.bottom<=card.getBoundingClientRect().top
          }).length
          return [edge,count]
        }''')
        self.assertLessEqual(top, 330)
        self.assertLessEqual(controls, 12)
        cards.first.get_by_role('button', name='更多').click()
        self.assertTrue(cards.first.get_by_role('button', name='按段浏览').is_visible())
        self.assertEqual(cards.first.get_by_role('button', name='所有出现的位置').count(), 0)

    def test_recent_excludes_the_current_chat_but_search_can_find_it(self):
        self.fixture.add('bohrium:current-chat', preview.MINE, '当前聊天自己',
                         [('user', 'current-chat-marker 这是当前聊天的原话。')], 0)
        self.fixture.changed()
        page=self.page(462,host='rail',currentSession='bohrium:current-chat')
        page.locator('.recent .result-card').first.wait_for()
        self.assertNotIn('当前聊天自己',page.locator('.recent').inner_text())
        self.assertIn('当前聊天自己',page.locator('.active-conversation').inner_text())
        self.assertIn('当前会话',page.locator('.active-conversation').inner_text())
        self.assertEqual(self.asked('recent')[-1]['limit'],11)
        self.search(page,'current-chat-marker')
        self.assertTrue(self.asked('pair_search')[-1]['include_current'])
        self.assertIn('当前聊天自己',page.locator('.result-card').first.inner_text())

    def test_compare_without_search_lists_recent_sessions_with_checkboxes(self):
        page=self.page(462,900,dpr=1.5,host='rail')
        page.locator('.tabs').get_by_role('button',name='比较').click()
        cards=page.locator('.recent .result-card')
        cards.first.wait_for()
        checks=page.locator('.recent .result-card input[type=checkbox]')
        self.assertGreaterEqual(checks.count(),2)
        checks.nth(0).check()
        checks.nth(1).check()
        self.assertFalse(page.locator('.basket [data-key=compare]').is_disabled())

    def test_recent_loads_twenty_more_and_keeps_scroll_position(self):
        page=self.page(462,host='dsh')
        cards=page.locator('.recent .result-card')
        cards.first.wait_for()
        self.assertEqual(self.asked('recent')[-1]['limit'],10)
        more=page.get_by_role('button',name='再显示 20 个')
        more.wait_for()
        more.scroll_into_view_if_needed()
        before=self.scroll(page)
        calls=len(self.asked('recent'))
        more.click()
        self.wait_for_call(page,'recent',calls+1)
        total=self.fixture.op_recent({})['total']
        page.wait_for_function('n=>document.querySelectorAll(".recent .result-card").length===n',arg=min(total,30))
        self.assertEqual(self.asked('recent')[-1]['limit'],30)
        self.assertEqual(self.scroll(page),before)
        self.assertEqual(page.get_by_role('button',name='再显示 20 个').count(),0)

    def test_partial_coverage_keeps_totals_older_link_and_reason_link(self):
        self.fixture.sources['codex'].update(state='failed',note='目录没有读取权限')
        self.fixture.sources['kimi'].update(state='partial',note='会话还在写入')
        page=self.page(462,host='rail')
        coverage=page.locator('[data-key=coverage]')
        coverage.get_by_role('button',name='看原因').wait_for()
        text=coverage.inner_text()
        self.assertRegex(text,r'已收录 \d+ 个会话（最近 30 天）')
        self.assertIn('还有 1 个更早的',text)
        self.assertIn('有 2 个来源没有读到',text)
        self.assertIn('link',coverage.get_by_role('button',name='看原因').get_attribute('class'))
        coverage.get_by_role('button',name='看原因').click()
        self.assertIn('目录没有读取权限',page.locator('.plain').inner_text())

    def test_model_hint_waits_for_status_and_hides_for_keyword_mode(self):
        self.fixture.model_ready=False
        release=threading.Event()
        started=threading.Event()
        self.addCleanup(release.set)
        def hold(args):
            if args.get('action')=='status':
                started.set()
                release.wait(5)
        self.fixture.gates['index_manage']=hold
        page=self.page(462,host='rail')
        self.assertTrue(started.wait(3))
        self.assertEqual(page.locator('.model-hint').count(),0)
        release.set()
        page.locator('.model-hint .model-download').wait_for()
        self.fixture.gates.pop('index_manage',None)

        self.fixture.model_mode='keyword'
        release=threading.Event()
        started=threading.Event()
        def hold_keyword(args):
            if args.get('action')=='status':
                started.set()
                release.wait(5)
        self.fixture.gates['index_manage']=hold_keyword
        page=self.page(462,host='rail')
        self.assertTrue(started.wait(3))
        with page.expect_response(lambda response: response.request.method=='POST'
                                  and '"op":"index_manage"' in (response.request.post_data or '')) as received:
            release.set()
        self.assertTrue(received.value.ok)
        self.assertEqual(page.locator('.model-hint').count(),0)
        self.fixture.gates.pop('index_manage',None)

    def test_a_click_on_download_shows_its_progress_at_once(self):
        self.fixture.model_ready=False
        page=self.page(462,host='rail')
        page.wait_for_timeout(1500)                       # nothing else is refreshing the panel by then
        page.locator('.model-hint .model-download').click()
        page.locator('.model-hint .model-download',has_text='正在准备下载').wait_for(timeout=1500)
        self.fixture.model_install=dict(state='downloading',percent=42)
        page.locator('.model-hint .model-download',has_text='正在下载 42%').wait_for()
        self.fixture.model_ready=True
        page.locator('.model-hint').wait_for(state='detached')

    def test_ready_model_is_text_and_dsh_filter_shares_the_search_row(self):
        page=self.page(462,host='rail')
        self.settings(page)
        model=page.locator('.settings .model-download-row')
        page.get_by_text('语义检索已就绪，换个说法也能搜到').wait_for()
        self.assertIn('语义检索已就绪，换个说法也能搜到',model.inner_text())
        self.assertEqual(model.get_by_role('button').count(),0)
        self.assertLess(page.locator('.rangebar .range-actions').bounding_box()['y'],
                        page.locator('.rangebar>p').bounding_box()['y'])
        self.assertEqual(page.locator('.settings>.rangebar').evaluate('e=>getComputedStyle(e).marginTop'),'0px')
        dsh=self.page(462,host='dsh')
        toggle=dsh.locator('[data-key=filters]')
        self.assertTrue(toggle.evaluate('e=>!!e.closest("form[role=search]")'))
        self.assertEqual(dsh.locator('.finder-controls').count(),0)
        rail=self.page(462,host='rail')
        self.assertTrue(rail.locator('[data-key=filters]').evaluate('e=>!!e.closest(".finder-controls")'))

    def test_two_clicks_continue_a_search_result_into_the_composer(self):
        page = self.page(462, host='rail')
        self.search(page, '最后要交什么格式')
        card = page.locator('.result-card').first
        card.get_by_role('button', name='接着聊').click()
        page.get_by_role('heading', name='接着聊').wait_for()
        page.get_by_role('button', name='放进聊天输入框').click()
        page.locator('.basket[aria-label="草稿操作"]').wait_for()
        page.wait_for_function("preview.drafts.length > 0")
        self.assertEqual(len(page.evaluate('preview.drafts')), 1)
        self.assertEqual(self.asked('handoff')[-1]['query'], '最后要交什么格式')

    def test_empty_single_session_handoff_can_ask_ai_to_read_it_directly(self):
        self.fixture.add('codex:empty-draft', preview.MINE, '格式待继续',
                         [('user', '这里只记了一句，不包含要求或结论。')], 0)
        self.fixture.changed()
        page = self.page(462, host='rail')
        self.search(page, '格式待继续')
        title = page.locator('.result-card [data-key^="title:"]').first.inner_text()[:60]
        page.locator('.result-card').first.get_by_role('button', name='接着聊').click()
        page.get_by_role('button', name='让 AI 直接读这个会话').wait_for()
        page.get_by_role('button', name='让 AI 直接读这个会话').click()
        page.wait_for_function("preview.drafts.length > 0")
        prompt = page.evaluate('preview.drafts.at(-1).prompt')
        self.assertEqual(prompt, f'请用会话汇总找到我之前的会话「{title}」（session=codex:empty-draft），读完后接着往下做。')
        page.locator('.empty [role=status]').wait_for()

    def test_reading_the_chat_itself_is_offered_beside_a_draft(self):
        page = self.page(462, host='rail')
        page.locator('[data-key^="go:"]').first.click()
        page.locator('[data-key=insert]').wait_for()
        page.locator('[data-key=read-direct]').click()
        page.locator('.basket p[role=status]').wait_for()
        self.assertIn('（session=', page.evaluate('preview.drafts.at(-1).prompt'))

    def test_older_sessions_link_starts_full_range_scan(self):
        page = self.page(462, host='rail')
        before = len(self.asked('manual_refresh'))
        before_range = len(self.asked('index_manage'))
        page.locator('[data-key=coverage]').get_by_role('button', name='也收录').click()
        self.wait_for_call(page, 'index_manage', before_range+1)
        self.wait_for_call(page, 'manual_refresh', before+1)
        self.assertEqual(self.asked('index_manage')[-1], {'op':'index_manage','action':'set_index_days','days':0})
        self.assertEqual(self.fixture.range_days, 0)
        self.assertEqual(self.fixture.range_older, 0)

    def test_settings_keep_range_model_refresh_and_advanced_management(self):
        self.fixture.model_ready = False
        page = self.page(462, host='rail')
        self.assertEqual(page.locator('[data-key=settings]').get_attribute('aria-expanded'), 'false')
        self.settings(page)
        bar = page.locator('.rangebar')
        self.assertIn('收录范围', bar.inner_text())
        self.assertEqual(set(bar.locator('button[data-range]').evaluate_all('items=>items.map(e=>e.dataset.range)')), {'30', '90', '0'})
        page.locator('.settings .model-download-row').wait_for()
        self.assertIn('装好后，换个说法也能搜到', page.locator('.settings').inner_text())
        self.assertTrue(page.get_by_role('button', name='刷新').is_visible())
        advanced = page.get_by_text('高级：索引、词表与修复')
        self.assertTrue(advanced.is_visible())
        self.assertTrue(page.locator('.tabs').evaluate(
            "e=>!!(e.compareDocumentPosition(document.querySelector('.settings'))&Node.DOCUMENT_POSITION_FOLLOWING)"))
        advanced.click()
        page.locator('.manage').wait_for()
        page.locator('.vocab').wait_for()
        self.assertIn('可在上面的「语义模型」下载',page.locator('.manage').inner_text())

    def test_project_scope_segments_update_recent_request(self):
        page = self.page(462, host='rail')
        group = page.locator('[data-key=project-scope]')
        self.assertEqual(group.get_by_role('button', name='当前项目').get_attribute('aria-pressed'), 'true')
        self.assertEqual(self.asked('recent')[-1]['scope'], {'cwd': [preview.MINE]})
        before = len(self.asked('recent'))
        group.get_by_role('button', name='全部项目').click()
        self.wait_for_call(page, 'recent', before+1)
        self.assertEqual(self.asked('recent')[-1]['scope'], {})
        self.assertEqual(group.get_by_role('button', name='全部项目').get_attribute('aria-pressed'), 'true')

    def test_recent_refresh_keeps_old_cards_and_does_not_refetch_reports(self):
        page = self.page(462, host='rail')
        page.locator('.recent .result-card').first.wait_for()
        reports = len(self.asked('reports'))
        recent = len(self.asked('recent'))
        self.scroll(page, 200)
        release = threading.Event()
        started = threading.Event()
        self.addCleanup(release.set)
        calls = 0

        def hold(args):
            nonlocal calls
            calls += 1
            if calls >= 1:
                started.set()
                release.wait(5)

        self.fixture.gates['recent'] = hold
        self.fixture.running = dict(kind='startup', phase='scan', source='codex', done=1, total=2, started=self.fixture.now)
        self.fixture.add('codex:arrived', preview.MINE, '刚读到的会话', [('user', '正在扫描时加入的原话。')], 0)
        self.fixture.changed()
        page.wait_for_timeout(1600)
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        self.wait_for_call(page, 'recent', recent+1)
        self.assertTrue(started.wait(1))
        self.assertGreaterEqual(page.locator('.recent .result-card').count(), 1)
        self.assertEqual(page.locator('.recent').get_by_text('刚读到的会话').count(), 0)
        self.assertEqual(len(self.asked('reports')), reports)
        before = self.scroll(page)
        release.set()
        page.get_by_text('刚读到的会话').wait_for()
        self.assertEqual(self.scroll(page), before)

    def test_recent_prompts_are_put_into_the_composer(self):
        page = self.page(462, host='rail')
        prompts = [
            ('接着上次的进度', '列出我最近的会话，让我选一个，然后接着往下做。'),
            ('找一段讨论', '帮我找一下以前的讨论，列出会话让我选。主题：'),
            ('对比两次方案', '帮我找出以前的两次讨论，对照需求和结论有什么变化。主题：'),
        ]
        for label, prompt in prompts:
            page.get_by_role('button', name=label).click()
            self.assertEqual(page.evaluate('preview.drafts.at(-1).prompt'), prompt)

    def test_daily_selects_most_recent_day_with_content(self):
        page = self.page()
        page.locator('.tabs').get_by_role('button', name='每日汇总').click()
        date = page.locator('select[aria-label="日报日期"]')
        date.wait_for()
        days = self.fixture.op_reports({})['days']
        content_day = next(item['day'] for item in days if item['messages'] > 0)
        self.assertEqual(date.input_value(), content_day)
        self.assertEqual(page.get_by_text('这一天没有会话。').count(), 0)
        newest = days[0]['day']
        date.select_option(newest)
        page.get_by_text('这一天没有会话。').wait_for()
        self.assertEqual(page.locator('.metrics').count(), 0)
        self.assertTrue(page.locator('.daily-search').evaluate(
            "e=>!!(e.compareDocumentPosition(document.querySelector('.daily-content'))&Node.DOCUMENT_POSITION_PRECEDING)"))

    def test_daily_default_tracks_a_new_day_until_the_user_selects_one(self):
        page=self.page()
        page.locator('.tabs').get_by_role('button',name='每日汇总').click()
        date=page.locator('select[aria-label="日报日期"]')
        date.wait_for()
        before=date.input_value()
        self.fixture.new_report_day=True
        next_day=self.fixture.op_reports({})['days'][0]['day']
        self.settings(page)
        calls=len(self.asked('manual_refresh'))
        page.locator('.index-status').get_by_role('button',name='刷新').click()
        self.wait_for_call(page,'manual_refresh',calls+1)
        page.wait_for_function('day=>document.querySelector(\'select[aria-label="日报日期"]\')?.value===day',arg=next_day)
        self.assertNotEqual(before,next_day)

    def test_onboarding_screenshots_use_synthetic_mixed_language_sessions(self):
        self.seed()
        page = self.page(462, 900, dpr=1.5, host='rail')
        page.locator('.recent .result-card').first.wait_for()
        self.screen_shot(page, 'bohrium-default')
        self.search(page, 'onboarding-marker')
        page.locator('.result-card').first.wait_for()
        self.screen_shot(page, 'bohrium-results')
        self.search(page, 'no-such-onboarding-session')
        page.locator('.empty[data-status]').wait_for()
        self.screen_shot(page, 'bohrium-no-results')
        page.locator('[data-key=results]').get_by_role('button', name='清除').click()
        page.locator('.recent .result-card').first.wait_for()
        self.settings(page)
        self.screen_shot(page, 'bohrium-settings')
        page.locator('[data-key=settings]').click()
        page.locator('.tabs').get_by_role('button', name='找会话').click()
        self.search(page, '最后要交什么格式')
        page.locator('.result-card').first.get_by_role('button', name='接着聊').click()
        page.locator('.preview').wait_for()
        page.locator('[data-key=read-direct]').wait_for()
        self.screen_shot(page, 'bohrium-handoff')
        page.locator('.tabs').get_by_role('button', name='每日汇总').click()
        page.locator('.digest').first.wait_for()
        self.screen_shot(page, 'bohrium-daily')
        page.context.close()
        page=self.page(462,900,dpr=1.5,host='rail')
        page.locator('.tabs').get_by_role('button',name='比较').click()
        page.locator('.recent .result-card input[type=checkbox]').first.wait_for()
        page.locator('.recent .result-card input[type=checkbox]').nth(0).check()
        page.locator('.recent .result-card input[type=checkbox]').nth(1).check()
        self.screen_shot(page,'bohrium-compare')
        page.context.close()

        page = self.page(1080, 900, host='dsh')
        page.locator('.recent .result-card').first.wait_for()
        self.screen_shot(page, 'dsh-default')
        self.search(page, '样品')
        page.locator('.result-card').first.wait_for()
        self.screen_shot(page, 'dsh-results')


# Texts with less contrast than WCAG AA asks for, measured against everything that is painted behind them.
CONTRAST = '''()=>{
  const canvas=document.createElement('canvas').getContext('2d',{willReadFrequently:true})
  const rgba=c=>{canvas.clearRect(0,0,1,1);canvas.fillStyle='#000';canvas.fillStyle=c;canvas.fillRect(0,0,1,1);return [...canvas.getImageData(0,0,1,1).data]}
  const over=(top,below)=>top.slice(0,3).map((v,i)=>v*top[3]/255+below[i]*(1-top[3]/255))
  const light=c=>{const [r,g,b]=c.map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4});return .2126*r+.7152*g+.0722*b}
  const bad=new Set(),walker=document.createTreeWalker(document.querySelector('.asm'),NodeFilter.SHOW_TEXT)
  for(let n;n=walker.nextNode();){
    const e=n.parentElement
    if(!n.data.trim() || !e.getClientRects().length || e.closest('style,option,.sr,:disabled')) continue
    let below=getComputedStyle(document.documentElement).colorScheme==='dark'?[18,18,18]:[255,255,255],alpha=1
    const chain=[];for(let x=e;x;x=x.parentElement) chain.unshift(getComputedStyle(x))
    for(const s of chain) {below=over(rgba(s.backgroundColor),below);alpha*=+s.opacity}
    const color=rgba(getComputedStyle(e).color);color[3]*=alpha
    const [a,b]=[light(over(color,below)),light(below)].sort((x,y)=>y-x)
    if((a+.05)/(b+.05)<4.5) bad.add(((a+.05)/(b+.05)).toFixed(2)+' '+e.tagName+'.'+e.className+' '+n.data.trim().slice(0,20))
  }
  return [...bad]}'''


class IndexManagement(Browser):
    def open_manage(self):
        page = self.page()
        self.settings(page)
        page.get_by_text('高级：索引、词表与修复').click()
        page.locator('.manage').wait_for()
        page.locator('.manage-rows li').first.wait_for()
        self.manage_page = page
        return page

    def until(self, check, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            if check():
                return
            # The sync Playwright API only runs route handlers while it is being called; a bare
            # sleep would starve the requests this test is waiting for.
            self.manage_page.wait_for_timeout(50)
        self.fail('等待超时')

    def refreshed(self, page, before):
        """Wait until the incremental scan started by an action has finished in the invented backend."""
        try:
            self.until(lambda: len(self.asked('manual_refresh')) > before and self.fixture.running is None)
        except AssertionError:
            self.fail('等待增量检查超时：' + repr([call.get('op') + ':' + str(call.get('action', '')) for call in self.fixture.log[-10:]])
                      + ' running=' + repr(self.fixture.running) + ' failures=' + repr(self.fixture.failures[-2:])
                      + ' notice=' + repr(page.locator('.settings .index-line').inner_text()) + ' manage='
                      + repr(page.locator('.manage').inner_text()[-300:]))
        page.locator('.manage-state[data-state="ready"]').wait_for()

    def test_range_all_finds_old_sessions_and_survives_reopen(self):
        page = self.page(460, host='rail')
        self.settings(page)
        range_bar = page.locator('.rangebar')
        range_bar.locator('button[data-range="30"]').wait_for()
        self.assertEqual(range_bar.locator('button[data-range="30"]').get_attribute('aria-pressed'), 'true')
        self.assertEqual(range_bar.get_by_text('收录范围').count(), 1)
        before = len(self.asked('manual_refresh'))
        range_bar.locator('button[data-range="0"]').click()
        self.until(lambda: len(self.asked('manual_refresh')) > before and self.fixture.running is None
                   and self.fixture.range_older == 0)
        self.search(page, '范围测试旧会话')
        self.assertIn('范围外的旧会话', page.locator('.result-card').first.inner_text())
        self.reopen(page)
        self.settings(page)
        self.assertEqual(page.locator('.rangebar button[data-range="0"]').get_attribute('aria-pressed'), 'true')

    def test_bohrium_model_button_and_range_fit_narrow_rails(self):
        self.fixture.model_ready = False
        self.fixture.model_install = {'state':'failed', 'message':'连接超时'}
        for width in (360, 460):
            page = self.page(width, host='rail')
            self.settings(page)
            bar = page.locator('.rangebar')
            model = page.locator('.settings .model-download-row')
            retry = model.get_by_role('button', name='重试下载')
            retry.wait_for()
            self.assertIn('连接超时', model.inner_text())
            self.assertEqual(page.locator('.asm').evaluate('e=>e.scrollWidth<=e.clientWidth'), True)
            self.assertEqual(bar.evaluate('e=>e.scrollWidth<=e.clientWidth'), True)
            self.assertEqual(model.evaluate('e=>e.scrollWidth<=e.clientWidth'), True)
            self.shot(page, f'{width}-range-model')

    def test_install_phase_and_failure_reuse_the_model(self):
        self.fixture.model_ready=False
        old=self.fixture.manage_status
        def cached():
            value=old()
            value['model'].update(missing=[],invalid=[])
            return value
        self.fixture.manage_status=cached
        self.fixture.model_install=dict(state='installing',updatedAt=int(time.time()*1000)-4000,message='正在安装推理组件')
        page=self.page(360,host='rail')
        page.get_by_text('模型已下载。3 分钟无下载进展会停止，最长 10 分钟。可以照常搜索。').first.wait_for()
        self.assertLessEqual(page.locator('.asm').evaluate('e=>e.scrollWidth-e.clientWidth'),0)
        self.shot(page,'components-time')
        self.fixture.model_install=dict(state='failed',message='推理组件安装超时，已校验的文件会保留。')
        self.fixture.changed()
        page.get_by_role('button',name='重试安装').first.wait_for(timeout=6000)
        self.shot(page,'components-retry')
        self.assertIn('安装超时',page.locator('.asm').inner_text())

    def test_model_download_progress_note_replaces_sticky_success_message(self):
        self.fixture.model_ready = False
        page = self.page(460, host='rail')
        self.settings(page)
        bar = page.locator('.settings')
        bar.get_by_role('button', name='下载语义模型 (135 MB)').click()
        bar.get_by_role('button', name='正在准备下载…').wait_for()
        self.assertIn('下载期间可以照常搜索', bar.inner_text())
        self.assertNotIn('已开始在后台下载', page.locator('.asm').inner_text())

        self.fixture.model_ready = True
        self.fixture.model_install = {'state':'done'}
        self.fixture.changed()
        page.get_by_text('语义检索已就绪，换个说法也能搜到').wait_for(timeout=5000)
        self.assertEqual(page.locator('.settings .model-download-row').get_by_role('button').count(),0)
        self.assertNotIn('下载期间可以照常搜索', bar.inner_text())

    def test_index_management_states_pause_rebuild_and_clear(self):
        page = self.open_manage()
        manage = page.locator('.manage')
        self.assertEqual([t.strip() for t in manage.locator('.manage-rows li strong').all_inner_texts()],
                         ['来源扫描', '关键词索引', '语义向量索引', '个人词表'])
        text = manage.inner_text()
        for expected in ('已读取', '已索引', '已完成', '磁盘占用', '最近成功', '模型', '可用', '待确认术语 2'):
            self.assertIn(expected, text)
        before, refreshes = len(self.fixture.sessions), len(self.asked('manual_refresh'))
        page.locator('[data-key="manage:pause"]').click()
        page.locator('.manage-state[data-state="paused"]').wait_for()
        self.assertIn({'op': 'index_manage', 'action': 'pause'}, self.asked('index_manage'))
        self.assertIn('已暂停，不再编码', manage.inner_text())
        self.assertIn('已索引', manage.inner_text(), '关键词检索在暂停时仍然可用')
        page.locator('[data-key="manage:resume"]').click()
        self.refreshed(page, refreshes)
        self.assertIn({'op': 'index_manage', 'action': 'resume'}, self.asked('index_manage'))
        page.locator('[data-key="manage:mode"]').click()
        page.locator('.manage-state[data-state="keyword"]').wait_for()
        self.assertIn({'op': 'index_manage', 'action': 'set_model_mode', 'mode': 'keyword'}, self.asked('index_manage'))
        self.assertIn('仅关键词模式', manage.inner_text())
        refreshes = len(self.asked('manual_refresh'))
        page.locator('[data-key="manage:mode"]').click()
        self.refreshed(page, refreshes)
        self.assertIn({'op': 'index_manage', 'action': 'set_model_mode', 'mode': 'auto'}, self.asked('index_manage'))
        # Rebuilding vectors asks first, keeps the keyword index and only then calls the backend.
        page.locator('[data-key="manage:rebuild-vectors"]').click()
        page.locator('.manage-ask').wait_for()
        self.assertIn('关键词索引保留', page.locator('.manage-ask').inner_text())
        self.assertEqual(len(self.fixture.sessions), before)
        self.assertFalse(any(call.get('action') == 'rebuild' for call in self.asked('index_manage')))
        refreshes = len(self.asked('manual_refresh'))
        page.locator('[data-key="manage:confirm"]').click()
        self.refreshed(page, refreshes)
        self.assertIn({'op': 'index_manage', 'action': 'rebuild', 'mode': 'vectors', 'confirm': True}, self.asked('index_manage'))
        self.assertEqual(len(self.fixture.sessions), before)
        # Clearing needs a second confirmation that names what is kept.
        page.locator('[data-key="manage:clear"]').click()
        alert = page.locator('.manage-ask')
        alert.wait_for()
        self.assertIn('不会删除原始聊天', alert.inner_text())
        self.assertIn('手动词表 aliases.json', alert.inner_text())
        self.assertEqual(len(self.fixture.sessions), before)
        page.locator('[data-key="manage:confirm"]').click()
        page.locator('.manage-state[data-state="empty"]').wait_for()
        self.assertIn({'op': 'index_manage', 'action': 'clear', 'confirm': True}, self.asked('index_manage'))
        self.assertEqual(len(self.fixture.cleared_sessions), before)
        self.assertTrue(all('messages' in session for session in self.fixture.cleared_sessions))
        self.assertIn('已清除派生索引', manage.inner_text())

    def test_personal_vocabulary_can_be_reviewed_and_controlled(self):
        page = self.open_manage()
        vocab = page.locator('.vocab')
        page.locator('[data-key="vocab:term:ap"]').wait_for()
        text = vocab.inner_text()
        for expected in ('AP', '年度计划', '待确认词条', '暂停自动积累', '个人词表增强', '清空个人词表'):
            self.assertIn(expected, text)
        page.locator('[data-key="vocab:confirm:term:ap"]').click()
        vocab.get_by_text('已确认。').wait_for()
        self.assertEqual(self.asked('vocab_decide')[-1], {'op': 'vocab_decide', 'kind': 'term', 'id': 'ap', 'action': 'confirm'})
        page.locator('[data-key="vocab:reject:term:sop"]').click()
        vocab.get_by_text('已拒绝。').wait_for()
        self.assertEqual(self.asked('vocab_decide')[-1], {'op': 'vocab_decide', 'kind': 'term', 'id': 'sop', 'action': 'reject'})
        page.locator('[data-key="vocab:rename:term:hplc"]').click()
        page.locator('[data-key="vocab:draft"]').fill('高效液相色谱')
        page.locator('[data-key="vocab:save-rename"]').click()
        vocab.get_by_text('已改名并确认。').wait_for()
        self.assertEqual(self.asked('vocab_decide')[-1], {'op': 'vocab_decide', 'kind': 'term', 'id': 'hplc', 'action': 'rename', 'surface': '高效液相色谱'})
        self.until(lambda: '高效液相色谱' in vocab.inner_text())
        page.locator('[data-key="vocab:confirm:rel:rel-ap"]').click()
        vocab.get_by_text('已确认。').wait_for()
        self.assertEqual(self.asked('vocab_decide')[-1], {'op': 'vocab_decide', 'kind': 'relation', 'id': 'rel-ap', 'action': 'confirm'})
        page.locator('[data-key="vocab:pause"]').click()
        vocab.get_by_text('已暂停自动积累个人词表。').wait_for()
        self.assertEqual(self.asked('vocab_pause')[-1], {'op': 'vocab_pause', 'paused': True})
        page.locator('[data-key="vocab:enhance"]').click()
        vocab.get_by_text('已关闭个人词表增强。').wait_for()
        self.assertEqual(self.asked('vocab_settings')[-1], {'op': 'vocab_settings', 'enhance': False})
        page.locator('[data-key="vocab:clear"]').click()
        page.get_by_text('清空个人词表会删除自动积累的词条').wait_for()
        page.locator('[data-key="vocab:confirm-clear"]').click()
        vocab.get_by_text('已清空个人词表；手动词表 aliases.json 未改动。').wait_for()
        self.assertEqual(self.asked('vocab_clear')[-1], {'op': 'vocab_clear'})
        self.until(lambda: '还没有待确认或已确认的词条与关系' in vocab.inner_text())


class Layout(Browser):
    def test_every_width_and_theme_is_readable_without_sideways_scrolling(self):
        self.fixture.sources['codex'].update(state='failed', note='目录 E:/一个很长的目录名称/仍然很长/codex/sessions 没有读取权限，保留上次内容')
        problems = '''e=>{const box=e.getBoundingClientRect(),bad=[]
            if(e.scrollWidth>e.clientWidth) bad.push('scroll '+e.scrollWidth+'>'+e.clientWidth)
            for(const n of e.querySelectorAll('*')) {
              const r=n.getBoundingClientRect()
              if(!r.width || n.closest('.sr') || n.closest('.markdown table') || n.closest('.preview')&&!n.matches('.preview')) continue
              if(r.right>box.right+1 || r.left<box.left-1) bad.push(n.tagName+'.'+n.className+' '+Math.round(r.left-box.left)+'..'+Math.round(r.right-box.left))
            }
            return bad.slice(0,5)}'''
        for width, theme in ((320, 'light'), (320, 'dark'), (360, 'light'), (360, 'dark'),
                             (462, 'light'), (462, 'dark'), (1080, 'light'), (1080, 'dark')):
            page = self.page(width, 1000, host='rail' if width < 700 else 'dsh', theme=theme, strict=1)

            def look(name):
                with self.subTest(width=width, theme=theme, view=name):
                    self.assertEqual((page.locator('.asm').evaluate(problems), page.evaluate(CONTRAST)), ([], []))
                self.shot(page, f'{width}-{theme}-{name}')
            page.locator('.recent .result-card').first.wait_for()
            look('find')
            self.settings(page)
            look('settings')
            page.locator('[data-key=settings]').click()
            page.locator('.tabs').get_by_role('button', name='每日汇总').click()
            page.locator('.digest').first.wait_for()
            page.locator('.digest').first.click()
            self.settings(page)
            page.locator('.index-status .index-text').click()
            self.assertIn('没有读取权限', page.locator('.index-status .plain').inner_text())
            page.locator('.tabs').get_by_role('button', name='每日汇总').click()
            look('daily')
            page.locator('.tabs').get_by_role('button', name='找会话').click()
            if width < 700:
                page.locator('[data-key=project-scope]').get_by_role('button', name='全部项目').click()
            self.choose(page, '时间', '自定义日期')
            page.locator('input[type=date]').first.fill('2026-01-01')
            self.search(page, '样品')
            page.locator('.result-card').first.get_by_role('button', name='更多').click()
            page.get_by_role('button', name='按段浏览').first.click()
            page.get_by_role('button', name='所有出现的位置').first.click()
            page.locator('.passage input').first.check()
            page.locator('.passage-row').nth(12).wait_for()
            look('results')
            page.locator('.result-card .title').first.click()
            page.get_by_text('工具操作（').click()
            page.locator('.op-row').first.wait_for()
            look('reader')
            page.get_by_role('button', name='← 返回').click()
            self.search(page, QUESTION)
            self.assertEqual(self.asked('pair_search')[-1]['query'], QUESTION)
            page.locator('.results .result-card').first.wait_for()
            for title in ('成图修订', '成图初版'):
                card = next((item for item in page.locator('.results .result-card', has_text=title).all()
                             if item.locator('.project-name').get_attribute('title') == preview.MINE), None)
                self.assertIsNotNone(card, title)
                card.locator('input[type=checkbox]').first.check()
            page.locator('.basket .grow').click()
            page.get_by_role('button', name='看原话').first.click()
            page.locator('pre mark').wait_for()
            look('evidence')
            page.get_by_role('button', name='← 返回').click()
            page.locator('.basket').get_by_role('button', name='比较', exact=True).click()
            page.get_by_role('heading', name='两段会话的比较').wait_for()
            look('report')
            page.locator('.asm .primary').first.click()
            page.locator('.preview').wait_for()
            page.get_by_text('冲突（1）').click()
            page.get_by_text('已被替代的旧要求（1）').click()
            look('handoff')
            self.scroll(page, 100000)
            look('handoff-end')
            page.locator('.tabs').get_by_role('button', name='项目').click()
            if width > 700:
                page.get_by_text('来源与读取状态').click()
            page.locator('.source-row').first.wait_for()
            look('sources')
            page.locator('.tabs').get_by_role('button', name='比较').click()
            look('compare')
            page.context.close()


if __name__ == '__main__':
    unittest.main()

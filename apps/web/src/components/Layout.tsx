import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import { api } from '../lib/api';
import { useApi } from '../hooks/useApi';
import { practiceLink } from '../lib/practice';
import { Icon, type IconName } from './Icons';
import { Logo } from './PracticeArt';

type Entry = { to: string; label: string; icon: IconName; short?: string; hint?: string };
const primary: Entry[] = [
  { to: '/', label: '练习台', icon: 'home', short: '首页' },
  { to: '/topics', label: '专项练习', icon: 'book', short: '题库', hint: '自测 题库 准备复试' },
  { to: '/simulation', label: '模拟面试', icon: 'mic', short: '模拟', hint: '快速练习 标准模拟' },
  { to: '/reviews', label: '练习记录', icon: 'history', short: '记录', hint: '复盘 历史 录音' },
];
const tools: Entry[] = [
  { to: '/benchmarks', label: '语音评测', icon: 'chart', hint: '错误率 转写 ASR' },
  { to: '/benchmarks/noise', label: '噪声检测', icon: 'noise', hint: '噪声实验' },
  { to: '/models', label: '模型状态', icon: 'cpu', hint: '推理 服务 延迟' },
];

function NavItems({ entries, mobile = false, close }: { entries: Entry[]; mobile?: boolean; close?: () => void }) {
  return <>{entries.map(item =>
    <NavLink key={item.to} to={item.to} end={item.to === '/' || item.to === '/benchmarks'}
      title={item.label} aria-label={item.label} onClick={close}
      className={({ isActive }) => 'nav-link' + (isActive ? ' active' : '')}>
      <Icon name={item.icon} /><span>{mobile ? item.short : item.label}</span>
    </NavLink>)}</>;
}

function QuickFind({ close }: { close: () => void }) {
  const { data, loading, error } = useApi(() => api.topics(), []);
  const [input, setInput] = useState('');
  const [index, setIndex] = useState(0);
  const navigate = useNavigate();
  const query = input.normalize('NFKC').trim().toLowerCase();
  const match = (text: string) => text.normalize('NFKC').toLowerCase().includes(query);
  const pages: Entry[] = [...primary, ...tools,
    { to: '/reviews?tab=answers', label: '全部作答', icon: 'layers' },
    { to: '/reviews?tab=review', label: '待复习', icon: 'undo' },
    { to: '/reviews?tab=practice', label: '单题练习', hint: '单题记录', icon: 'list' },
  ];
  const hits: Entry[] = pages.filter(page => match(page.label + ' ' + (page.hint ?? '')));
  if (query) for (const topic of data ?? []) {
    if (match(topic.title + ' ' + topic.summary + ' ' + topic.category)) {
      hits.push({ to: '/topics/' + encodeURIComponent(topic.id), icon: 'book', label: topic.title });
    }
    for (const q of topic.questions) if (match(q.prompt)) {
      hits.push({ to: practiceLink(topic.id, q.id), icon: 'mic', label: q.prompt, short: topic.title });
    }
  }
  const current = Math.min(index, hits.length - 1);
  useEffect(() => {
    document.getElementById('hit-' + current)?.scrollIntoView({ block: 'nearest' });
  }, [current]);
  return <div className="finder">
    <div className="finder-input">
      <Icon name="search" size={21}/>
      <input placeholder="搜索题目、主题和功能" aria-label="搜索题目、主题和功能" role="combobox"
        aria-expanded="true" aria-controls="results" autoComplete="off" value={input}
        aria-activedescendant={current >= 0 ? 'hit-' + current : undefined}
        onChange={e => { setInput(e.target.value); setIndex(0); }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing || !hits.length) return;
          if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
            e.preventDefault();
            setIndex((current + (e.key === 'ArrowUp' ? -1 : 1) + hits.length) % hits.length);
          }
          if (e.key === 'Enter' && hits[current]) { e.preventDefault(); close(); navigate(hits[current].to); }
        }}/>
      <button type="button" className="icon-button" onClick={close} aria-label="关闭搜索"><Icon name="close" /></button>
    </div>
    <div className="finder-results" role="listbox" id="results" aria-label="搜索结果">
      {hits.map((hit, i) => <button type="button" role="option" tabIndex={-1} key={hit.to} id={'hit-' + i}
        aria-selected={current === i} onClick={() => { close(); navigate(hit.to); }}>
        <Icon name={hit.icon} size={18} /><span>{hit.icon === 'mic' && hit.short && query && hit.to.startsWith('/topics/') && <small>{hit.short}</small>}{hit.label}</span>
        <Icon name={current === i ? 'return' : 'right'} size={16} />
      </button>)}
    </div>
    {query && (loading || error || !hits.length) && <p className="finder-message" role="status">
      {loading ? '正在读取题库…' : error ? '题库暂时不可用' : '没有匹配结果'}
    </p>}
  </div>;
}

export function AppLayout() {
  const [panel, setPanel] = useState<'search' | 'tools' | null>(null);
  const [compact, setCompact] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const { pathname, hash } = useLocation();
  const navigationType = useNavigationType();
  const close = () => setPanel(null);
  const toolActive = tools.some(t => pathname === t.to);
  useLayoutEffect(() => {
    if (!hash && navigationType !== 'POP') window.scrollTo({ top: 0, behavior: 'instant' });
    const pages = [...primary, ...tools];
    const active = pages.find(item => pathname === item.to) ?? pages.find(item => pathname.startsWith(item.to + '/'));
    document.title = active ? active.label + ' · 聆析' : '聆析';
    setPanel(null);
  }, [pathname, hash, navigationType]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault(); setPanel(p => p === 'search' ? null : 'search');
      }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);
  useLayoutEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (panel) {
      if (!node.open) node.showModal();
      if (panel === 'search') node.querySelector('input')?.focus();
    } else node.close();
  }, [panel]);

  return <div className={'app-shell' + (compact ? ' compact' : '')}>
    <a className="skip-link" href="#main-content">跳到主要内容</a>
    <aside className="sidebar">
      <Link to="/" className="wordmark" aria-label="聆析首页"><Logo /><strong>聆析</strong><span>Lingxi</span></Link>
      <button type="button" className="quick-find" aria-label="搜索题目和功能" title="搜索题目和功能 (Ctrl K)" aria-keyshortcuts="Control+k Meta+k" onClick={() => setPanel('search')}>
        <Icon name="search" size={18} /><span>搜索</span><kbd>Ctrl K</kbd>
      </button>
      <nav className="main-nav" aria-label="主要导航"><NavItems entries={primary} /></nav>
      <nav className="main-nav tool-nav" aria-label="语音工具"><h2>语音工具</h2><NavItems entries={tools} /></nav>
      <button type="button" className="collapse-nav" onClick={() => setCompact(!compact)}
        aria-label={compact ? '展开侧栏' : '收起侧栏'} title={compact ? '展开侧栏' : '收起侧栏'}>
        <Icon name="panel" size={18}/><span>收起侧栏</span>
      </button>
    </aside>
    <header className="mobile-header">
      <Link to="/" className="wordmark" aria-label="聆析首页"><Logo /><strong>聆析</strong><span>Lingxi</span></Link>
      <button type="button" className="icon-button" aria-label="搜索题目和功能" onClick={() => setPanel('search')}><Icon name="search" /></button>
    </header>
    <main className="main-content" id="main-content" tabIndex={-1}><Outlet /></main>
    <nav className="mobile-nav" aria-label="底部导航"><NavItems entries={primary} mobile />
      <button type="button" className={'nav-link' + (toolActive ? ' active' : '')} onClick={() => setPanel('tools')}
        aria-label="语音工具" aria-haspopup="dialog" aria-expanded={panel === 'tools'}><Icon name="more" /><span>工具</span></button>
    </nav>
    <dialog className={'nav-dialog ' + (panel ?? '')} ref={dialog} aria-label={panel === 'tools' ? '语音工具' : '快速搜索'}
      onCancel={close} onClick={e => { if (e.target === dialog.current) close(); }}>
      {panel === 'search' && <QuickFind close={close} />}
      {panel === 'tools' && <div className="tools-sheet">
        <div className="section-title"><h2>语音工具</h2><button type="button" className="icon-button" aria-label="关闭工具" onClick={close}><Icon name="close" /></button></div>
        <NavItems entries={tools} close={close} />
      </div>}
    </dialog>
  </div>;
}

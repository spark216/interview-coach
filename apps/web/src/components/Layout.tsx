import { useEffect, useLayoutEffect, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigationType } from 'react-router-dom';
import { Icon, type IconName } from './Icons';

const navigation: Array<{ to: string; label: string; icon: IconName; end?: boolean }> = [
  { to: '/', label: '今日', icon: 'home', end: true },
  { to: '/topics', label: '准备复试', icon: 'book' },
  { to: '/simulation', label: '规则模拟', icon: 'mic' },
  { to: '/reviews', label: '复盘成长', icon: 'history' },
  { to: '/models', label: '模型状态', icon: 'cpu' },
  { to: '/benchmarks', label: '语音评测', icon: 'wave' },
];

export function AppLayout() {
  const [menuOpen, setMenuOpen] = useState(false);
  const location = useLocation();
  const navigationType = useNavigationType();

  useLayoutEffect(() => {
    // A new page starts at its heading. Leave anchors and browser history restoration alone.
    if (navigationType === 'PUSH' && !location.hash) window.scrollTo({ top: 0, behavior: 'instant' });
  }, [location.pathname, location.hash, navigationType]);

  useEffect(() => setMenuOpen(false), [location.pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setMenuOpen(false); };
    const onResize = () => { if (window.innerWidth > 900) setMenuOpen(false); };
    window.addEventListener('keydown', onKey);
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onResize);
    };
  }, [menuOpen]);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">跳到主要内容</a>
      <header className="mobile-header">
        <button className="icon-button" aria-label={menuOpen ? '关闭导航' : '打开导航'} aria-expanded={menuOpen} onClick={() => setMenuOpen((open) => !open)}>
          <Icon name={menuOpen ? 'close' : 'menu'} />
        </button>
        <span className="mobile-brand">聆析 · 面试工作台</span>
        <span className="privacy-dot">本地</span>
      </header>
      {menuOpen && <button className="nav-scrim" aria-label="关闭导航" onClick={() => setMenuOpen(false)} />}
      <aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}>
        <div className="brand-block">
          <div className="brand-seal" aria-hidden="true"><span>聆</span><span>析</span></div>
          <div><strong>聆析 Lingxi</strong><span>双语面试工作台</span></div>
        </div>
        <nav className="main-nav" aria-label="主要导航">
          {navigation.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <Icon name={item.icon} size={19} /><span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <Icon name="lock" size={17} />
          <p><strong>本地优先</strong><span>摄像头默认关闭<br />不生成虚拟 AI 评价</span></p>
        </div>
      </aside>
      <main className="main-content" id="main-content">
        <Outlet />
      </main>
    </div>
  );
}

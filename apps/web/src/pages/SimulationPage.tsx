import { Link } from 'react-router-dom';
import { useApi } from '../hooks/useApi';
import { useStartSession } from '../hooks/useStartSession';
import { api } from '../lib/api';
import { formatDate, modeLabel } from '../lib/format';
import { modes, resumable, sessionLink } from '../lib/practice';
import { Icon } from '../components/Icons';
import { LocalNote, PageHeader } from '../components/UI';

export function SimulationPage() {
  const { start, starting, error } = useStartSession();
  const { data } = useApi(() => api.sessions(), []);
  const pending = data?.filter(resumable);
  const latest = pending?.[0];

  return <div className="page simulation-page">
    <PageHeader title="模拟面试" actions={<Link className="text-link" to="/reviews?tab=sessions"><Icon name="history" size={17} />模拟记录</Link>} />
    {latest && <div className="surface resume-session">
      <span className="resume-icon"><Icon name="history" /></span>
      <div>
        <h2>{modeLabel(latest.mode)} · 已答 {latest.answeredCount ?? 0} / {latest.questionCount} 题</h2>
        <time dateTime={latest.startedAt}>{formatDate(latest.startedAt, true)}</time>
      </div>
      <div className="page-actions">
        {pending && pending.length > 1 && <Link className="text-link" to="/reviews?status=in_progress">全部进行中 ({pending.length})</Link>}
        <Link className="button button-secondary" to={sessionLink(latest)}>继续作答<Icon name="arrow" size={16} /></Link>
      </div>
    </div>}
    <div className="mode-grid">
      {modes.map(mode => <section key={mode.id} className={'surface mode-card ' + mode.id}>
        <header>
          <span><Icon name={mode.id === 'quick' ? 'play' : 'mic'} size={25} /></span>
          <div>
            <h2>{mode.title}</h2>
            <p><Icon name="list" size={16} />{mode.count} 题<Icon name="clock" size={15} />约 {mode.duration}</p>
          </div>
        </header>
        <ol>{mode.stages.map((stage, i) => <li key={stage}><span>{i + 1}</span>{stage}</li>)}</ol>
        <button type="button" className="button button-primary" disabled={starting} onClick={() => void start(mode.id)}>
          开始{mode.title}<Icon name="arrow" size={17} />
        </button>
      </section>)}
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <LocalNote>录音时才会请求麦克风权限，也可以直接打字。</LocalNote>
  </div>;
}

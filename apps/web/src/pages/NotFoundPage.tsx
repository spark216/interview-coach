import { Link } from 'react-router-dom';
import { Icon } from '../components/Icons';

export function NotFoundPage() {
  return <div className="page not-found"><span>404</span><h1>这页不在复试工作台里</h1><p>地址可能有误，或这条本地记录已经被移除。</p><Link className="button button-primary" to="/"><Icon name="back" size={17} />返回今日</Link></div>;
}

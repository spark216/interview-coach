import { Link } from 'react-router-dom';
import { Icon } from '../components/Icons';

export function NotFoundPage() {
  return <div className="page not-found"><h1>找不到页面</h1><Link className="button button-primary" to="/"><Icon name="back" size={17} />返回练习台</Link></div>;
}

import type { SVGProps } from 'react';

export type IconName = 'home' | 'book' | 'mic' | 'history' | 'cpu' | 'menu' | 'close' | 'arrow' | 'clock' | 'calendar' | 'play' | 'check' | 'alert' | 'lock' | 'chevron' | 'refresh' | 'search' | 'file' | 'square' | 'wave' | 'back' | 'edit' | 'external' | 'panel' | 'noise' | 'right' | 'chart' | 'headphones' | 'layers' | 'more' | 'plus' | 'filter' | 'down' | 'return' | 'target' | 'list' | 'undo';

const paths: Record<IconName, React.ReactNode> = {
  panel: <><rect x="2.5" y="4" width="19" height="16" rx="3"/><path d="M9 4v16M5.5 9h.3m-.3 3h.3"/></>,
  noise: <path d="M2 10v4m4-8v12m4-15v18m4-11v4m4-8v12m4-9v6"/>,
  chart: <><path d="M3 20V4m0 16h18M8 15v-4m5 4V5m5 10V8"/></>,
  right: <path d="m9 6 6 6-6 6"/>,
  headphones: <><path d="M3 14v-2a9 9 0 1 1 18 0v2"/><rect x="3" y="12" width="5" height="9" rx="2"/><rect x="16" y="12" width="5" height="9" rx="2"/></>,
  layers: <path d="m3 7 9-5 9 5-9 5-9-5Zm0 5 9 5 9-5M3 17l9 5 9-5"/>,
  more: <><circle cx="5" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="19" cy="12" r="1" fill="currentColor"/></>,
  plus: <path d="M12 5v14M5 12h14"/>,
  filter: <path d="M4 6h16M7 12h10m-7 6h4"/>,
  down: <path d="M12 3v17M5 13l7 7 7-7"/>,
  return: <path d="M20 5v9H4m6-6-6 6 6 6"/>,
  target: <><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1" fill="currentColor"/></>,
  list: <path d="M9 6h12M9 12h12M9 18h12M3 6h.4M3 12h.4M3 18h.4"/>,
  undo: <path d="M4 4v6h6m-6 0a9 9 0 1 1 .4 6"/>,
  home: <><path d="M3 10.5 12 3l9 7.5"/><path d="M5.5 9.5V21h13V9.5M9 21v-7h6v7"/></>,
  book: <><path d="M4 4.5A2.5 2.5 0 0 1 6.5 2H11v18H6.5A2.5 2.5 0 0 0 4 22Z"/><path d="M20 4.5A2.5 2.5 0 0 0 17.5 2H13v18h4.5A2.5 2.5 0 0 1 20 22Z"/></>,
  mic: <><rect x="8" y="2" width="8" height="13" rx="4"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4M8 22h8"/></>,
  history: <><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3.5 2"/></>,
  cpu: <><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3"/><rect x="9" y="9" width="6" height="6"/></>,
  menu: <path d="M4 6h16M4 12h16M4 18h16"/>,
  close: <path d="m6 6 12 12M18 6 6 18"/>,
  arrow: <><path d="M5 12h14M14 7l5 5-5 5"/></>,
  back: <><path d="M19 12H5M10 7l-5 5 5 5"/></>,
  clock: <><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></>,
  calendar: <><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M8 3v4M16 3v4M3 10h18M8 14h.01M12 14h.01M16 14h.01M8 18h.01M12 18h.01"/></>,
  play: <path d="m8 5 11 7-11 7Z"/>,
  check: <path d="m5 12 4 4L19 6"/>,
  alert: <><path d="M10.3 3.6 2.4 18a2 2 0 0 0 1.8 3h15.6a2 2 0 0 0 1.8-3L13.7 3.6a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/></>,
  lock: <><rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/></>,
  chevron: <path d="m8 10 4 4 4-4"/>,
  refresh: <><path d="M20 7v5h-5M4 17v-5h5"/><path d="M6.1 8a7 7 0 0 1 11.7-2.6L20 8M4 16l2.2 2.6A7 7 0 0 0 17.9 16"/></>,
  search: <><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></>,
  file: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6M8 13h8M8 17h6"/></>,
  square: <rect x="6" y="6" width="12" height="12" rx="1"/>,
  wave: <path d="M3 12h2l2-7 3 14 3-11 3 8 2-4h3"/>,
  edit: <><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4Z"/></>,
  external: <><path d="M14 3h7v7M10 14 21 3"/><path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5"/></>,
};

interface IconProps extends SVGProps<SVGSVGElement> {
  name: IconName;
  size?: number;
}

export function Icon({ name, size = 20, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false" {...props}>
      {paths[name]}
    </svg>
  );
}

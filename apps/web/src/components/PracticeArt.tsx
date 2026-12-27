import { useId } from 'react';
import type { Topic } from '../types';

export function Logo() {
  return <span className="logo" aria-hidden="true">
    <svg viewBox="0 0 36 36" fill="none">
      <path stroke="currentColor" strokeWidth="3.2" strokeLinecap="round" d="M7 16v5m5.5-10v14M18 7v22m5.5-18v14M29 15v6"/>
    </svg>
  </span>;
}

// Decorative artwork. Metering and real microphone waveforms live in AudioRecorder.
export function StudioMic() {
  const base = useId().replace(/:/g, '');
  const id = (name: string) => base + name;
  const paint = (name: string) => `url(#${id(name)})`;
  return <svg viewBox="0 0 360 250" aria-hidden="true" className="studio-art" fill="none">
    <defs>
      <linearGradient id={id('case')} x1="0" x2="1" y1="0" y2="0">
        <stop stopColor="#8986fa"/><stop offset=".09" stopColor="#c0c9ff"/>
        <stop offset=".22" stopColor="#fafbff"/><stop offset=".4" stopColor="#eceeff"/>
        <stop offset=".73" stopColor="#a3a5fa"/><stop offset=".94" stopColor="#7974d9"/>
        <stop offset="1" stopColor="#b9b5ff"/>
      </linearGradient>
      <linearGradient id={id('arm')} x1="0" x2="1" y1="0" y2=".1">
        <stop stopColor="#ebeaff"/><stop offset=".16" stopColor="#a6a8ff"/><stop offset=".48" stopColor="#6e6ad8"/>
        <stop offset=".86" stopColor="#3c348d"/><stop offset="1" stopColor="#a39cff"/>
      </linearGradient>
      <linearGradient id={id('mesh')} x1="0" x2=".88" y1="0" y2=".58">
        <stop stopColor="#fbfcff"/><stop offset=".45" stopColor="#cfceff"/><stop offset=".9" stopColor="#8883d6"/><stop offset="1" stopColor="#665fb9"/>
      </linearGradient>
      <pattern id={id('holes')} width="5" height="4.2" patternUnits="userSpaceOnUse">
        <circle cx="1" cy="1" r=".92" fill="#312877"/><circle cx="3.5" cy="3.1" r=".94" fill="#312877"/>
      </pattern>
      <linearGradient id={id('glow')} x1="0" y1="0" x2="0" y2="1">
        <stop stopColor="white" stopOpacity=".46"/><stop offset="1" stopColor="#c6beff" stopOpacity="0"/>
      </linearGradient>
      <filter id={id('shadow')} x="-70%" y="-35%" width="260%" height="200%">
        <feDropShadow dx="8" dy="14" stdDeviation="9" floodColor="#221563" floodOpacity=".42"/>
      </filter>
    </defs>
    <g stroke="#e1e3ff">
      {[77,101,126,153].map((r,i)=><circle key={r} cx="198" cy="118" r={r} opacity={.24-.042*i}/>)}
    </g>
    <g stroke="#e5e8ff" strokeWidth="2.5" strokeLinecap="round">
      {Array.from({length: 49},(_,i)=>{
        const h=1.5+(Math.sin(i*2.74)+1.12)*(.6+11*Math.sin(i*.16)**4);
        return <path key={i} d={`M${i*7+9} ${118-h}v${h*2}`} opacity={Math.min(.46,i/27)}/>;
      })}
    </g>
    <g transform="translate(194 113) rotate(18)" filter={paint('shadow')}>
      <rect x="-10" y="72" width="20" height="43" rx="4" fill={paint('case')}/>
      <rect x="-10" y="77" width="20" height="8" fill="#49449e" opacity=".47"/>
      <path d="M-43 112Q-42 101 0 101T43 112V118Q41 125 0 125T-43 118Z" fill={paint('arm')}/>
      <ellipse cx="0" cy="112" rx="43" ry="8" fill={paint('case')}/>
      <path d="M-58 2V22a58 58 0 0 0 116 0V2" stroke="#393483" strokeWidth="13" strokeLinecap="round"/>
      <path d="M-59 1V20a57 57 0 0 0 114 0V1" stroke={paint('arm')} strokeWidth="10" strokeLinecap="round"/>
      <path d="M-61 1V20a59 59 0 0 0 118 0V1" stroke="#e6e9ff" strokeOpacity=".6" strokeWidth="2"/>
      <rect x="-60" y="-2" width="119" height="18" rx="5" fill="#544eaa"/>
      <rect x="-43" y="-88" width="86" height="151" rx="42" fill={paint('case')} stroke="#dedfff" strokeWidth="1.4"/>
      <path d="M-41 -16v-30a41 41 0 1 1 82 0v30c-12 6-70 6-82 0Z" fill={paint('mesh')}/>
      <path d="M-41 -16v-30a41 41 0 1 1 82 0v30c-12 6-70 6-82 0Z" fill={paint('holes')}/>
      <path d="M-41 -16v-30a41 41 0 1 1 82 0v30c-12 6-70 6-82 0Z" fill={paint('glow')}/>
      <path d="M-42 -14c11 6 72 6 84 0" stroke="#494898" strokeWidth="3.5"/>
      <path d="M-41 -11c11 6 70 6 82 0" stroke="#fff" strokeOpacity=".7" strokeWidth="1.8"/>
      <circle cx="-5" cy="15" r="11" fill="#433d95"/>
      <circle cx="-6" cy="14" r="9.8" fill={paint('case')}/>
      <path d="M-6 7v4" stroke="#453b91" strokeWidth="2" strokeLinecap="round"/>
      <rect x="-10" y="35" width="9" height="4" rx="2" fill="#4e4bab"/>
      <rect x="-9" y="35" width="7" height="2.8" rx="1.4" fill="#77ffdc"/>
      <circle cx="-58" cy="5" r="9" fill={paint('case')}/><circle cx="-58" cy="5" r="4" fill="#6c65c1"/>
      <circle cx="56" cy="5" r="8" fill={paint('arm')}/><circle cx="56" cy="5" r="4" fill="#c4bdf7"/>
    </g>
  </svg>;
}

export function TopicIcon({ topic }: { topic: Pick<Topic, 'title' | 'id'> }) {
  const key = (topic.id + ' ' + topic.title).toLowerCase();
  const [style, icon] = /英语|英文|english/.test(key)
    ? ['violet', <path d="M3 3.5h18v13H10l-5 4v-4H3zM9 13l3-6 3 6m-5-2h4"/>]
    : /注意力|神经|transformer|深度/.test(key)
    ? ['blue', <><circle cx="6" cy="5" r="2.5"/><circle cx="18" cy="7" r="2.5"/><circle cx="12" cy="19" r="2.5"/><path d="m8.5 5.4 7 1.2M7 7.5l4 9M17 9.5l-4 7"/></>]
    : /概率|抽样|统计|probab|数学/.test(key)
    ? ['jade', <><path d="M11 3a9 9 0 1 0 10 10H11V3Z"/><path d="M14 3a9 9 0 0 1 7 7h-7V3Z"/></>]
    : /cpp|c\+\+|编程|代码/.test(key)
    ? ['sky', <path d="m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16"/>]
    : /排序|算法|sort|结构/.test(key)
    ? ['amber', <path d="M5 4v16m-3-3 3 3 3-3M11 5h3m-3 5h6m-6 5h8m-8 5h11"/>]
    : /项目|经历|project/.test(key)
    ? ['rose', <><rect x="2" y="7" width="20" height="13" rx="3"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M2 12q10 4 20 0m-10 0v3"/></>]
    : ['violet', <path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>];
  return <span className={`topic-icon ${style}`}><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{icon}</svg></span>;
}

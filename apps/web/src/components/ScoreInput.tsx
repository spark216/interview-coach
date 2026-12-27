import { useId } from 'react';

export const scoreRubric = [
  { score: 0, title: '需要重学', description: '未回答或核心内容有误' },
  { score: 1, title: '部分覆盖', description: '方向正确，部分要点缺失' },
  { score: 2, title: '回答完整', description: '准确、清晰，答到关键点' },
];

export function ScoreInput({ value, onChange, disabled = false }: {
  value: number | null; onChange: (score: number) => void; disabled?: boolean;
}) {
  const name = useId();
  return <fieldset className="score-fieldset" disabled={disabled}>
    <legend>自评</legend>
    <div className="score-options">
      {scoreRubric.map(item => <label key={item.score} title={item.description} className="score-option">
        <input type="radio" name={name} value={item.score} checked={value === item.score} onChange={() => onChange(item.score)} />
        <span className="score-number">{item.score}</span>{item.title}
      </label>)}
    </div>
  </fieldset>;
}

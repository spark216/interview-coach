const rubric = [
  { score: 0, title: '需要重学', description: '没有答出，或核心内容不正确' },
  { score: 1, title: '部分覆盖', description: '方向正确，但机制、例子或边界有缺口' },
  { score: 2, title: '回答完整', description: '内容准确，结构清楚，能解释关键点' },
];

export function ScoreInput({ value, onChange, disabled = false }: { value: number | null; onChange: (score: number) => void; disabled?: boolean }) {
  return (
    <fieldset className="score-fieldset" disabled={disabled}>
      <legend>你的自评 <span>0 / 1 / 2，非 AI 评分</span></legend>
      <div className="score-options" role="radiogroup" aria-label="用户自评，0 到 2 分">
        {rubric.map((item) => (
          <button
            type="button"
            role="radio"
            aria-checked={value === item.score}
            key={item.score}
            className={`score-option ${value === item.score ? 'selected' : ''}`}
            onClick={() => onChange(item.score)}
          >
            <span className="score-number">{item.score}</span>
            <span><strong>{item.title}</strong><small>{item.description}</small></span>
          </button>
        ))}
      </div>
    </fieldset>
  );
}

export const scoreRubric = rubric;

function Step({ href, label, children }: { href?: string; label: string; children: string }) {
  return href ? <a className="lane-step" href={href} aria-label={label}>{children}</a>
    : <span className="lane-step" aria-hidden="true">{children}</span>;
}

export function LaneHeader({ title, edition, range, older, newer, archive }: {
  title: string; edition?: string; range?: string; older?: string; newer?: string; archive?: string;
}) {
  return <header className="lane-head">
    <h1>{title}</h1>
    {edition && <div className="lane-stepper">
      <Step href={older} label="이전 호">‹</Step>
      <span className="lane-edition">{edition}{range && <small>{range}</small>}</span>
      <Step href={newer} label="다음 호">›</Step>
    </div>}
    {archive && <a className="lane-archive" href={archive}>지난 호 전체 →</a>}
  </header>;
}

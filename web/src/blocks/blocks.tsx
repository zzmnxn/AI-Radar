import type { ResearchCard } from "../lib/types.gen";

type Block = NonNullable<ResearchCard["blocks"]>[number];

const tones = { info: "참고", warn: "주의", security: "보안" };

/** Every string goes in as a React text node; unknown types render nothing. */
function BlockView({ block }: { block: Block }) {
  switch (block.type) {
    case "steps":
      return <ol className="block block-steps">{block.items.map((item, i) => (
        <li key={i}><b>{item.title}</b><p>{item.body}</p>{item.code && <pre><code>{item.code}</code></pre>}</li>
      ))}</ol>;
    case "code":
      return <figure className="block"><figcaption>{block.lang}</figcaption><pre><code>{block.code}</code></pre></figure>;
    case "comparison":
      return <div className="block block-table"><table>
        <thead><tr>{block.columns.map((column, i) => <th key={i} scope="col">{column}</th>)}</tr></thead>
        <tbody>{block.rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell}</td>)}</tr>)}</tbody>
      </table></div>;
    case "checklist":
      return <ul className="block block-checklist">{block.items.map((item, i) => <li key={i}>{item}</li>)}</ul>;
    case "callout":
      return <p className={`block block-callout ${block.tone}`}><b>{tones[block.tone]}</b> {block.text}</p>;
    case "advisory":
      const ids = block.ids.filter((id) => !/^f:[^\s]+#\d+$/.test(id));
      return <dl className="block block-advisory">
        {!!ids.length && <><dt>식별자</dt><dd>{ids.join(", ")}</dd></>}
        <dt>영향</dt><dd>{block.affected}</dd>
        {block.fixed && <><dt>수정 버전</dt><dd>{block.fixed}</dd></>}
        <dt>조치</dt><dd>{block.action}</dd>
        {block.exploited != null && <><dt>실제 악용</dt><dd>{block.exploited ? "확인됨" : "확인되지 않음"}</dd></>}
      </dl>;
    case "timeline":
      return <ol className="block block-timeline">{block.items.map((item, i) => <li key={i}><b>{item.date}</b> {item.label}</li>)}</ol>;
    case "facts":
      return <dl className="block block-facts">{block.items.map((item, i) => (
        <div key={i}><dt>{item.label}</dt><dd>{item.value}</dd></div>
      ))}</dl>;
    case "text":
      return <section className="block block-text"><b>{block.title}</b><p>{block.body}</p></section>;
    default:
      return null;
  }
}

export function Blocks({ blocks }: { blocks: Block[] }) {
  return <>{blocks.map((block, i) => <BlockView key={i} block={block} />)}</>;
}

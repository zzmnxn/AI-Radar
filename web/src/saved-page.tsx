import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { techHash } from "./lib/archive";
import { migrateSaved, readSaved, toggleSaved } from "./lib/saved";
import type { EditorialArchiveV1 } from "./lib/types.gen";

const storageKey = "radar-saved";

export function useSaved(archive?: EditorialArchiveV1) {
  const [initial] = useState(() => {
    try {
      const raw = localStorage.getItem(storageKey);
      return { entries: readSaved(raw), writable: true };
    } catch {
      return { entries: [], writable: false };
    }
  });
  const [writable, setWritable] = useState(initial.writable);
  const [entries, setEntries] = useState(initial.entries);
  const aliases = useMemo(() => new Map(Object.entries(archive?.aliases ?? {})), [archive]);
  const names = useMemo(() => new Map(archive?.items.map((item) => [item.technology_id, item.headline])), [archive]);
  const saved = useMemo(() => migrateSaved(entries, aliases, names), [entries, aliases, names]);

  useEffect(() => {
    const serialized = JSON.stringify(saved);
    if (serialized !== JSON.stringify(entries)) {
      setEntries((current) => current === entries ? saved : current);
      return;
    }
    if (!writable || entries === initial.entries) return;
    try { localStorage.setItem(storageKey, serialized); }
    catch { setWritable(false); }
  }, [entries, initial, saved, writable]);

  return {
    entries: saved,
    writable,
    has: (id: string) => saved.some((entry) => entry.technology_id === (aliases.get(id) ?? id)),
    toggle: (id: string, name: string) => {
      const now = new Date().toISOString();
      setEntries((current) => toggleSaved(migrateSaved(current, aliases, names), aliases.get(id) ?? id, name, now));
    },
  };
}

export const SavedContext = createContext<ReturnType<typeof useSaved> | null>(null);

export function SaveButton({ id, name }: { id: string; name: string }) {
  const saved = useContext(SavedContext);
  if (!saved) return null;
  const pressed = saved.has(id);
  return <button type="button" className="save-button" aria-pressed={pressed}
    aria-label={`${name} 저장`} onClick={() => saved.toggle(id, name)}>
    <span aria-hidden="true">{pressed ? "★" : "☆"}</span>
  </button>;
}

export function SavedPage({ archive, indexStatus, retry }: {
  archive?: EditorialArchiveV1;
  indexStatus: "loading" | "missing" | "error" | "ready";
  retry: () => void;
}) {
  const saved = useContext(SavedContext)!;
  const items = new Map(archive?.items.map((item) => [item.technology_id, item]));
  return <>
    <section className="lead">
      <h1>Saved</h1>
      <p role="status">{saved.writable ? "이 기기에만 저장돼요." : "저장소를 사용할 수 없어 이 탭에서만 기억해요."}</p>
    </section>
    {saved.entries.length ? <>
      {!archive && <p role="status">{indexStatus === "loading" ? "공개 기술을 확인하는 중이에요." : "공개 기술을 지금 확인할 수 없어요."}
        {indexStatus === "error" && <> <button type="button" onClick={retry}>다시 시도</button></>}
      </p>}
      <ul className="explore-list">
        {saved.entries.map((entry) => {
          const item = items.get(entry.technology_id);
          const name = item?.headline ?? entry.display_name ?? entry.technology_id;
          return <li key={entry.technology_id} className={archive && !item ? "saved-removed" : undefined}>
            {item ? <>
              <a href={techHash(item.detail_key)}><h2>{name}</h2>
                <p>{item.category} · Radar <time dateTime={item.briefing_date}>{item.briefing_date}</time></p>
              </a>
              <SaveButton id={item.technology_id} name={name} />
            </> : <>
              <div><h2>{name}</h2>{archive && <p>더 이상 공개되지 않은 기술</p>}</div>
              <button type="button" className="saved-remove" aria-label={`${name} 목록에서 지우기`}
                onClick={() => saved.toggle(entry.technology_id, name)}>목록에서 지우기</button>
            </>}
          </li>;
        })}
      </ul>
    </> : <section><p>아직 저장한 기술이 없어요.</p><a href="#explore">Explore에서 기술 찾기 →</a></section>}
  </>;
}

import { useQuery } from "@tanstack/react-query";
import { Download, Plus } from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router-dom";
import { get, type Rec } from "../api";
import { Await, Badge, Button, Empty, Page, Tabs } from "../ui";
import { RecordForm, RecordTable, useMeta, useOpenRecord } from "./Records";

const TYPES = ["epic", "feature", "user_story", "acceptance_criterion"];

/** Epic > feature > story > criteria, built from trace links. */
export function Stories() {
  const { projectId } = useParams();
  const meta = useMeta();
  const [tab, setTab] = useState("tree");
  const [adding, setAdding] = useState<{ type: string; parents: string[] } | null>(null);
  const query = useQuery<Record<string, Rec[]>>({
    queryKey: ["story-tree", projectId],
    queryFn: async () => Object.fromEntries(await Promise.all(TYPES.map(async (t) => [t, (await get(`/projects/${projectId}/records/${t}?limit=500`)).items]))),
  });
  return (
    <Page title="User stories" intro="Epics, features, stories and their acceptance criteria."
      actions={<><a className="btn" href={`/api/v1/projects/${projectId}/export/records?types=${TYPES.join(",")}`}><Download size={16} />Excel</a><Button kind="primary" onClick={() => setAdding({ type: "user_story", parents: [] })}><Plus size={16} />Add story</Button></>}>
      <Await query={meta}>{(m) => (
        <>
          <Tabs label="View" value={tab} onChange={setTab} tabs={[{ key: "tree", label: "Story map" }, ...TYPES.map((t) => ({ key: t, label: m.entities[t].plural }))]} />
          {tab !== "tree" ? <RecordTable key={tab} type={tab} meta={m.entities[tab]} /> : (
            <Await query={query}>{(d) => {
              const under = (type: string, code: string) => d[type].filter((r) => r.upstream?.includes(code));
              const inMap = new Set([...d.epic, ...d.feature].map((x) => x.code));
              const loose = d.user_story.filter((s) => !s.upstream?.some((c) => inMap.has(c)));
              const looseFeatures = d.feature.filter((f) => !f.upstream?.some((c) => d.epic.some((e) => e.code === c)));
              const story = (s: Rec) => <Story key={s.id} story={s} criteria={under("acceptance_criterion", s.code)} onAdd={() => setAdding({ type: "acceptance_criterion", parents: [s.code] })} />;
              const feature = (f: Rec) => <Group key={f.id} record={f} onAdd={() => setAdding({ type: "user_story", parents: [f.code] })}>{under("user_story", f.code).map(story)}</Group>;
              if (!d.epic.length && !d.feature.length && !d.user_story.length) return <div className="panel"><Empty title="No stories yet">Ask the Lead BA to convert your requirements into stories with acceptance criteria, or add one here.</Empty></div>;
              return (
                <div className="stack">
                  {d.epic.map((e) => <Group key={e.id} record={e} onAdd={() => setAdding({ type: "user_story", parents: [e.code] })}>{under("feature", e.code).map(feature)}{under("user_story", e.code).map(story)}</Group>)}
                  {looseFeatures.map(feature)}
                  {loose.length > 0 && <section className="panel"><header><h2>Stories outside an epic or feature</h2></header>{loose.map(story)}</section>}
                </div>
              );
            }}</Await>
          )}
          {adding && <RecordForm type={adding.type} meta={m.entities[adding.type]} parents={adding.parents} onClose={() => setAdding(null)} />}
        </>
      )}</Await>
    </Page>
  );
}

function Group({ record, children, onAdd }: { record: Rec; children: React.ReactNode; onAdd: () => void }) {
  const open = useOpenRecord();
  return <section className="panel"><header><button type="button" className="code" onClick={() => open(record)}>{record.code}</button><h2 className="grow">{record.title}</h2><Badge value={record.status} /><Button kind="quiet" onClick={onAdd}>Add story</Button></header><div style={{ padding: "0 0 0 12px" }} className="stack tight">{children}</div></section>;
}

function Story({ story: s, criteria, onAdd }: { story: Rec; criteria: Rec[]; onAdd: () => void }) {
  const open = useOpenRecord();
  return (
    <div style={{ padding: "12px 16px", borderBottom: "1px solid var(--line)" }}>
      <div className="row"><button type="button" className="code" onClick={() => open(s)}>{s.code}</button><strong className="grow">{s.title}</strong><Badge value={s.priority} /><Badge value={s.status} /></div>
      {s.as_a && <p>As a {s.as_a}, I want {s.i_want}, so that {s.so_that}.</p>}
      <p className="small muted">{s.upstream?.length ? `From ${s.upstream.join(", ")}` : "Not linked to a requirement"}{s.depends_on?.length ? `. Depends on ${s.depends_on.join(", ")}` : ""}</p>
      {criteria.length ? <details><summary className="small">{criteria.length} acceptance criteria</summary><ul className="list">{criteria.map((c) => (
        <li key={c.id}><button type="button" className="code" onClick={() => open(c)}>{c.code}</button> {c.title} {c.kind !== "positive" && <Badge value={c.kind} />}<div className="small muted">Given {c.given}, when {c.when}, then {c.then}</div></li>
      ))}</ul></details> : <Badge value="missing" label="No acceptance criteria" />}
      <Button kind="quiet" onClick={onAdd}>Add criterion</Button>
    </div>
  );
}

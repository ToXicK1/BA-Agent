import { useQuery } from "@tanstack/react-query";
import { Download, Sparkles } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { del, get, post } from "../api";
import { Await, Badge, Button, Empty, Meter, Page, Tabs, useAction } from "../ui";
import { Code, useOpenRecord } from "./Records";

const EXPECTED = new Set(["user_story", "acceptance_criterion", "test_case", "uat_scenario"]);

export function Traceability() {
  const { projectId } = useParams();
  const [tab, setTab] = useState("matrix");
  const query = useQuery<any>({ queryKey: ["traceability", projectId], queryFn: () => get(`/projects/${projectId}/traceability`) });
  return (
    <Page title="Traceability centre" intro="From business objective to acceptance. Gaps are calculated from links, not estimated."
      actions={<><a className="btn" href={`/api/v1/projects/${projectId}/export/traceability`}><Download size={16} />Excel</a><Link className="btn primary" to={`/p/${projectId}/assistant`} state={{ prompt: "Find missing traceability links and propose the ones the records clearly support." }}><Sparkles size={16} />Propose links</Link></>}>
      <Await query={query}>{(d) => {
        const proposed = d.graph.edges.filter((e: any) => !e.confirmed);
        return d.graph.nodes.length === 0 ? <div className="panel"><Empty title="Nothing to trace yet">Add objectives and requirements first.</Empty></div> : (
          <>
            <Tabs label="View" value={tab} onChange={setTab} tabs={[{ key: "matrix", label: "Matrix" }, { key: "map", label: "Lifecycle map" }, { key: "gaps", label: "Gaps", count: d.gaps.length }, { key: "proposed", label: "Proposed links", count: proposed.length }]} />
            {tab === "matrix" && <Matrix data={d} />}
            {tab === "map" && <Lifecycle graph={d.graph} />}
            {tab === "gaps" && (d.gaps.length ? <div className="panel table-wrap"><table><thead><tr><th>ID</th><th>Title</th><th>Gap</th><th>Severity</th></tr></thead><tbody>{d.gaps.map((g: any) => <tr key={g.code + g.gap}><td><Code code={g.code} /></td><td>{g.title}</td><td>{g.message}</td><td><Badge value={g.severity} /></td></tr>)}</tbody></table></div> : <div className="panel"><Empty title="No gaps">Every record is linked as expected.</Empty></div>)}
            {tab === "proposed" && <Proposed edges={proposed} nodes={d.graph.nodes} />}
          </>
        );
      }}</Await>
    </Page>
  );
}

function Matrix({ data }: { data: any }) {
  const stages = data.matrix.stages.filter((s: any) => !["business_requirement", "functional_requirement"].includes(s.key) || data.matrix.rows.some((r: any) => r.cells[s.key].length));
  const c = data.coverage;
  return (
    <div className="stack">
      <div className="panel"><div className="body grid-2">
        <Meter label="Requirements with stories" value={c.requirements_with_stories.covered} total={c.requirements_with_stories.total} />
        <Meter label="Stories with criteria" value={c.stories_with_criteria.covered} total={c.stories_with_criteria.total} />
        <Meter label="Requirements with tests" value={c.requirements_with_tests.covered} total={c.requirements_with_tests.total} />
        <Meter label="Requirements with UAT" value={c.requirements_with_uat.covered} total={c.requirements_with_uat.total} />
      </div></div>
      {data.matrix.rows.length ? <div className="panel table-wrap"><table className="matrix">
        <thead><tr><th>Requirement</th>{stages.map((s: any) => <th key={s.key}>{s.label}</th>)}<th>Acceptance</th></tr></thead>
        <tbody>{data.matrix.rows.map((r: any) => (
          <tr key={r.id}><td><Code code={r.code} /> {r.title}</td>
            {stages.map((s: any) => { const cell = r.cells[s.key]; return <td key={s.key} className={!cell.length && EXPECTED.has(s.key) ? "gap" : ""}>{cell.length ? cell.map((x: any) => <Code key={x.id} code={x.code} />) : EXPECTED.has(s.key) ? "Missing" : ""}</td>; })}
            <td>{r.acceptance && <Badge value={r.acceptance === "accepted" ? "accepted" : "pending"} label={r.acceptance === "accepted" ? "Accepted" : "UAT passed"} />}</td></tr>
        ))}</tbody>
      </table></div> : <div className="panel"><Empty title="No requirements yet" /></div>}
    </div>
  );
}

function Proposed({ edges, nodes }: { edges: any[]; nodes: any[] }) {
  const { projectId } = useParams();
  const confirm = useAction((id: string) => post(`/projects/${projectId}/links/${id}/confirm`), { done: "Link confirmed" });
  const remove = useAction((id: string) => del(`/projects/${projectId}/links/${id}`), { done: "Proposal rejected" });
  const node = (id: string) => nodes.find((n) => n.id === id);
  if (!edges.length) return <div className="panel"><Empty title="No proposals waiting">Links that agents propose appear here until a person confirms them.</Empty></div>;
  return <div className="panel"><ul className="todo">{edges.map((e) => { const a = node(e.from), b = node(e.to); return a && b && <li key={e.id}><div className="grow"><Code code={a.code} /> {a.title}<br /><span className="muted">leads to</span> <Code code={b.code} /> {b.title}</div><Button onClick={() => confirm.mutate(e.id)}>Confirm</Button><Button kind="quiet" onClick={() => remove.mutate(e.id)}>Reject</Button></li>; })}</ul></div>;
}

const W = 128, H = 30, GAP_X = 52, GAP_Y = 9, TOP = 34;

/** Columns are lifecycle stages. Selecting a record highlights everything connected to it. */
function Lifecycle({ graph }: { graph: any }) {
  const open = useOpenRecord();
  const [picked, setPicked] = useState<string | null>(null);
  const layout = useMemo(() => {
    const stages = graph.stages.filter((s: any) => graph.nodes.some((n: any) => n.stage === s.key));
    const at: Record<string, { x: number; y: number; node: any }> = {};
    let rows = 0;
    stages.forEach((s: any, col: number) => graph.nodes.filter((n: any) => n.stage === s.key).forEach((node: any, row: number) => { at[node.id] = { x: col * (W + GAP_X) + 2, y: TOP + row * (H + GAP_Y), node }; rows = Math.max(rows, row + 1); }));
    return { stages, at, width: stages.length * (W + GAP_X), height: TOP + rows * (H + GAP_Y) + 6 };
  }, [graph]);
  const related = useMemo(() => {
    if (!picked) return null;
    // Same rule as the server: a story that names its own requirement does not count for others through a shared epic.
    const type: Record<string, string> = Object.fromEntries(graph.nodes.map((n: any) => [n.id, n.type]));
    const edges = graph.edges.filter((e: any) => e.type === "derives");
    const container = (id: string) => type[id] === "epic" || type[id] === "feature";
    const direct = new Set(edges.filter((e: any) => type[e.from] === "requirement" && type[e.to] === "user_story").map((e: any) => e.to));
    const seen = new Set([picked]);
    const walk = (down: boolean) => {
      const queue = [picked];
      const done = new Set([picked]);
      while (queue.length) {
        const id = queue.pop();
        for (const e of edges) {
          const [near, far] = down ? [e.from, e.to] : [e.to, e.from];
          if (near !== id || done.has(far)) continue;
          if (down && !container(picked) && container(id!) && direct.has(far)) continue;
          seen.add(far);
          if (!down && direct.has(id!) && container(far)) continue;
          done.add(far);
          queue.push(far);
        }
      }
    };
    walk(true);
    walk(false);
    return seen;
  }, [picked, graph]);
  const sel = picked ? layout.at[picked]?.node : null;
  return (
    <div className="stack">
      <div className="row small"><span className="muted">Select a record to follow its chain. Dashed lines are unconfirmed proposals.</span>{sel && <><strong>{sel.code} {sel.title}</strong><Button onClick={() => open(sel)}>Open</Button><Button kind="quiet" onClick={() => setPicked(null)}>Clear</Button></>}</div>
      <div className="panel lifecycle" style={{ padding: 14 }}>
        <svg width={layout.width} height={layout.height} role="group" aria-label="Lifecycle map">
          {layout.stages.map((s: any, i: number) => <text key={s.key} className="stage" x={i * (W + GAP_X) + 2} y={16}>{s.label}</text>)}
          {graph.edges.filter((e: any) => e.type === "derives" && layout.at[e.from] && layout.at[e.to]).map((e: any) => {
            const a = layout.at[e.from], b = layout.at[e.to], x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2, on = related?.has(e.from) && related.has(e.to);
            return <path key={e.id} className={`${on ? "on" : related ? "off" : ""} ${e.confirmed ? "" : "proposed"}`} d={`M${x1},${y1} C${x1 + 26},${y1} ${x2 - 26},${y2} ${x2},${y2}`} />;
          })}
          {Object.values(layout.at).map(({ x, y, node }) => (
            <g key={node.id} role="button" tabIndex={0} aria-label={`${node.code} ${node.title}`} className={related?.has(node.id) ? "on" : related ? "off" : ""} onClick={() => setPicked(node.id)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setPicked(node.id); } }}>
              <title>{node.code} {node.title}</title><rect x={x} y={y} width={W} height={H} rx={5} /><text x={x + 8} y={y + 19}><tspan fontWeight={650}>{node.code}</tspan> {node.title.length > 9 ? node.title.slice(0, 8) + "…" : node.title}</text>
            </g>
          ))}
        </svg>
      </div>
    </div>
  );
}

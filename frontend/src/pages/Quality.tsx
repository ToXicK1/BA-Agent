import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { get, words } from "../api";
import { Await, Badge, Empty, Page, Tabs } from "../ui";
import { Code, RecordTable, useMeta } from "./Records";

export function Quality() {
  const { projectId } = useParams();
  const meta = useMeta();
  const [tab, setTab] = useState("rules");
  const [kind, setKind] = useState("");
  const query = useQuery<any>({ queryKey: ["quality", projectId], queryFn: () => get(`/projects/${projectId}/quality`) });
  return (
    <Page title="Requirement quality" intro="Rules check every record instantly. The validation agent adds what rules cannot see: contradictions, hidden assumptions and missing requirements."
      actions={<Link className="btn primary" to={`/p/${projectId}/assistant`} state={{ prompt: "Validate all requirements: find contradictions, missing requirements and anything untestable." }}><Sparkles size={16} />Run a full validation</Link>}>
      <Await query={query}>{(d) => (
        <>
          <div className="figures"><div><b>{d.average ?? "None"}</b><span>Average score of 100</span></div><div><b>{d.checked.requirements}</b><span>Requirements checked</span></div>{Object.entries(d.counts).map(([k, n]) => <div key={k}><b>{n as number}</b><span>{words(k)}</span></div>)}</div>
          <Tabs label="Quality" value={tab} onChange={setTab} tabs={[{ key: "rules", label: "Rule checks", count: d.issues.length }, { key: "findings", label: "Agent findings" }, { key: "scores", label: "Scores" }]} />
          {tab === "rules" && (d.issues.length ? <>
            <div className="toolbar"><select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">Any kind</option>{Object.keys(d.counts).map((k) => <option key={k} value={k}>{words(k)}</option>)}</select></div>
            <div className="panel table-wrap"><table><thead><tr><th>Records</th><th>Problem</th><th>How to fix it</th><th>Kind</th><th>Severity</th></tr></thead><tbody>{d.issues.filter((i: any) => !kind || i.kind === kind).map((i: any) => <tr key={i.codes.join() + i.rule}><td>{i.codes.map((c: string) => <div key={c}><Code code={c} /></div>)}</td><td>{i.message}</td><td>{i.suggestion}</td><td>{words(i.kind)}</td><td><Badge value={i.severity} /></td></tr>)}</tbody></table></div>
          </> : <div className="panel"><Empty title={d.checked.requirements ? "No rule problems found" : "No requirements to check yet"} /></div>)}
          {tab === "findings" && meta.data && <RecordTable type="finding" meta={meta.data.entities.finding} />}
          {tab === "scores" && <div className="panel table-wrap"><table><thead><tr><th>Requirement</th><th>Score</th></tr></thead><tbody>{Object.entries(d.scores).sort((a: any, b: any) => a[1] - b[1]).map(([c, s]) => <tr key={c}><td><Code code={c} /></td><td className="num">{s as number}</td></tr>)}</tbody></table></div>}
        </>
      )}</Await>
    </Page>
  );
}

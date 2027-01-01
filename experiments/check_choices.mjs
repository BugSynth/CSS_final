// Run with the same Node version used by the UI, after experiments.replay_choices.
import {readFileSync} from "node:fs";
import {join} from "node:path";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {diningChoices, matchFacts, matchTier} from "../frontend/src/session.ts";

const stats = {}, digest = createHash("sha256");
for (let i=0; i<149; i++) {
  const bytes=readFileSync(join(process.argv[2], String(i).padStart(3,"0")+".json"));
  digest.update(bytes);
  const view=JSON.parse(bytes);
  const rows=view.recommendation.ranking;
  const top=rows[0];
  const choices=diningChoices(view);
  const s=stats[view.group]??={full:0,partial:0,ask:0,pendingOnly:0,alternatives:0,saving:0,higher:0,dissent:0};
  assert.equal(new Set(choices.map(c=>c.row.business_id)).size,choices.length);
  if (view.ask) {
    assert.equal(choices.length,0);
    s.ask++;
  } else if (!top) {
    assert.ok(view.pending>0 && !choices.length);
    s.pendingOnly++;
  } else {
    assert.equal(choices[0]?.row,top);
    assert.ok(["full","partial"].includes(matchTier(top)));
    s[matchTier(top)]++;
    if (choices.length>1) s.alternatives++;
    if (matchFacts(view,top).some(f=>f.state==="PASS" && f.divided)) s.dissent++;
  }
  for (const {row,shop,title} of choices) {
    assert.ok(rows.includes(row) && matchTier(row)!=="tradeoff");
    assert.ok(!matchFacts(view,row).some(f=>f.state==="FAIL"));
    assert.ok(!view.request.max_avg_cost_cny || shop.avg_cost_cny<=view.request.max_avg_cost_cny);
    if (title.includes("分歧")) {
      assert.equal(matchTier(top),"full");
      assert.ok(matchFacts(view,top).some(f=>f.state==="PASS" && f.divided));
      assert.equal(shop.cuisine,choices[0].shop.cuisine);
      assert.equal(matchTier(row),"full");
      assert.ok(row.quality_score>=top.quality_score-20);
      const facts=matchFacts(view,row);
      assert.ok(facts.length && facts.every(f=>f.state==="PASS" && !f.divided));
    }
    if (title.includes("省钱")) {
      assert.ok(choices[0].shop.avg_cost_cny-shop.avg_cost_cny>=10);
      assert.ok(row.group_score>=top.group_score && row.quality_score>=top.quality_score-20);
      s.saving++;
    }
    if (title.includes("高")) {
      assert.ok(row.composite_score>top.composite_score);
      s.higher++;
    }
  }
  if (view.group==="web") console.log(view.case,choices.map(c=>[c.title,c.shop.name,c.note]));
}
assert.equal(stats.history.ask,10);
assert.equal(stats.history.pendingOnly,10);
assert.equal(stats.web.pendingOnly,1);
assert.equal(stats.validation.full+stats.validation.partial,60);
console.log(stats,digest.digest("hex"));

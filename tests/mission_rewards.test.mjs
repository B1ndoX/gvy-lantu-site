import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";

function app(document = { querySelector: () => ({}), querySelectorAll: () => [] }) {
  const source = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8").replace(/\nboot\(\);\s*$/, "");
  const context = { document, URL, URLSearchParams, window: { location: {href: "https://example.test/?q=private#old"}, getComputedStyle: () => ({ lineHeight: "14px" }) } };
  runInNewContext(`${source}\n globalThis.api = { state, initMissionRewards, missionSystemLabels, renderSources, renderMissionItems, renderMissionPools, renderMissionRequirements, renderBaseStats, renderQualitySummaryContent, renderDismantle, openMissionInfo, recordSearchText, recordMissions, recordWeaponType, recordSpecificationType, manufacturingSpecifications, recordClassGrade, recordSummary, renderRecordSummary, recordType, validPlan, planTotals, renderPlanBody, blueprintShareUrl, renderMaterialQuality, renderLocationSignals, renderMineralLocationGroups, mineralLocationEntries, mineralSystems, renderMineralSystems, mineralLocationSubline, mineralSignalBounds, recordMissionTypes, recordComponentClass, formatTime };`, context);
  runInNewContext("globalThis.api.renderResults = renderResults;", context);
  runInNewContext("Object.assign(globalThis.api, {renderMissionTags, shareUrl, renderMissionPlaces});", context);
  runInNewContext("globalThis.api.positionFilterMenu = positionFilterMenu;", context);
  runInNewContext("Object.assign(globalThis.api, {renderCompactableQualityValue, fitQualitySummary, acquisition, aggregateQualityEffects, renderMaterialQuality});", context);
  context.api.state.data = { missionRewards: { systems: [{ name: "Nyx", nameZh: "尼克斯" }, { name: "Pyro", nameZh: "派罗" }], missions: {} } };
  return context.api;
}

test("disabled, prior, unreleased and equipment awards are not live blueprint contracts", () => {
  const api = app();
  const paused = {id:"paused", title:"Defense", missionType:"Mercenary"};
  const req = {scenarioDisabled:true, board:null, parentId:null, hideInMobiGlas:false};
  api.state.data.missionRewards.missions.paused = {requirements:req};
  const r = {sources:[{missions:[paused]}]};
  assert.equal(api.acquisition(r), "unavailable");
  assert.equal(api.recordMissionTypes(r).length, 0);
  assert.match(api.renderSources(r), /data-mission-id="paused"/);
  assert.match(api.renderSources({...r, isDefault: true}), /默认解锁[^]*未开放/);
  assert.doesNotMatch(api.renderMissionTags(paused,req), /手环接取/);
  r.sources.push({missions:[{id:"open",title:"Open",missionType:"Refueling"}]});
  assert.equal(api.acquisition(r), "mission");
  assert.equal(api.recordMissionTypes(r).length, 1);
  assert.match(api.renderSources(r), /任务 1[^]*未开放/);
  r.sources = [{missions:[{id:"zero", chance:0}]}];
  assert.equal(api.acquisition(r), "unknown");
  r.sources = [{unreleased:true, missions:[]}];
  assert.equal(api.acquisition(r), "unavailable");
  r.sources.push({missions:[]});
  assert.equal(api.acquisition(r), "unknown");
  assert.equal(api.renderSources(r), "");
  r.sources = [{history:{missions:[{title:"Past"}]},gearEvent:"Other"}];
  assert.equal(api.acquisition(r), "unknown");
  assert.equal(api.renderSources(r), "");
  assert.match(api.renderMissionPools([{id:"p",trigger:"accept",chance:1}]), /接取任务/);
});

test("event milestones are not direct missions; a confirmed second channel is not lost", () => {
  const api = app();
  const event = {name: "Track <one>", points: 120000, percent: 100};
  const r = {sources: [{event, missions: []}, {event, missions: []}]};
  assert.equal(api.acquisition(r), "limited");
  const html = api.renderSources(r);
  assert.match(html, /Track &lt;one&gt;/);
  assert.equal(html.match(/120,000/g).length, 1);
  assert.match(html, /100%/);
  assert.doesNotMatch(html, /任务来源|当前可领/);
  r.sources.push({missions: [{id: "first", title: "First"}]});
  assert.equal(api.acquisition(r), "mission");
  assert.match(api.renderSources(r), /120,000[\s\S]*任务来源[\s\S]*First/);
  r.sources = [{missions: [], poolName: "Xenothreat"}];
  assert.equal(api.acquisition(r), "unknown");
  assert.doesNotMatch(api.renderSources(r), /限时/);
  r.isDefault = true;
  assert.equal(api.acquisition(r), "default");
  assert.match(api.renderSources(r), /默认解锁/);
  assert.equal(api.acquisition({sources: []}), "unknown");
});

test("suspect mitigation is isolated without changing the recipe or valid temperature effects", () => {
  const api = app();
  const modifier = {propertyKey: "armor_damagemitigation", startQuality: 0, endQuality: 1000, modifierAtStart: 9, modifierAtEnd: 1.1};
  const slots = [{modifiers: [modifier]}, {modifiers: [{...modifier, propertyKey: "armor_temperaturemin", modifierAtStart: 0.9}]}];
  const r = {id: "example", tiers: [{slots}]};
  assert.equal(api.acquisition(r), "unknown");
  assert.equal(api.renderMaterialQuality(r, slots[0], 0), "");
  assert.deepEqual([...api.aggregateQualityEffects(r).keys()], ["armor_temperaturemin"]);
  r.qualityStats = [{label: "blocked", value: 30, properties: [modifier.propertyKey]},
    {label: "valid", value: 40, properties: ["armor_temperaturemin"]}];
  assert.doesNotMatch(api.renderQualitySummaryContent(r), /blocked/);
  assert.match(api.renderQualitySummaryContent(r), /valid/);
  assert.equal(modifier.modifierAtStart, 9);
  modifier.modifierAtStart = 0.9;
  assert.equal(api.acquisition(r), "unknown");
  assert.equal(api.aggregateQualityEffects(r).size, 2);
  assert.match(api.renderQualitySummaryContent(r), /blocked/);
  r.recipeIssue = true;
  assert.equal(api.aggregateQualityEffects(r).size, 0);
  assert.equal(api.renderMaterialQuality(r, slots[1], 1), "");
});

test("large quality values keep full precision unless a layout explicitly chooses compact text", () => {
  const api = app();
  for (const [value, full, short] of [[200000,"200,000 km/s","20万km/s"], [209834.2,"209,834.2 km/s","21万km/s"], [230775.57,"230,775.57 km/s","23万km/s"], [205000,"205,000 km/s","21万km/s"], [-205000,"-205,000 km/s","-21万km/s"], [10000,"10,000 km/s","1万km/s"]]) {
    const html = api.renderCompactableQualityValue(value, 2, "km/s");
    assert.ok(html.includes(`title="${full}"`));
    assert.ok(html.includes(`data-short="${short}"`));
    assert.ok(html.endsWith(`>${full}</abbr>`));
  }
  assert.equal(api.renderCompactableQualityValue(9999, 2, "km/s"), "9,999 km/s");
  const comparison = api.renderQualitySummaryContent({qualityStats:[{label:"速度",value:200000,digits:2,unit:"km/s",properties:[]}]});
  assert.match(comparison, /<small><abbr[^>]*title="200,000 km\/s"[^>]*data-short="20万km\/s"/);
  assert.match(comparison, /<b><abbr[^>]*title="200,000 km\/s"[^>]*data-short="20万km\/s"/);
  const unsafe = api.renderCompactableQualityValue(200000, 2, '<img src=x onerror="bad">');
  assert.doesNotMatch(unsafe, /<img/);
  assert.match(unsafe, /&lt;img/);
  assert.equal(api.renderBaseStats({ baseStats:[{label:"速度",value:200000,digits:2,unit:"km/s"}] }).includes("compact-number"), false);
});

test("quality fitting keeps large values with their label and restores full text when it fits", () => {
  let width = 200, probes = 0, removed = 0, compact = false;
  const makeStyle = () => ({ minHeight:"", removeProperty(key) { if (key === "min-height") this.minHeight = ""; } });
  const numbers = [
    {dataset:{full:"209,834.2 km/s",short:"21万km/s"},textContent:"209,834.2 km/s"},
    {dataset:{full:"230,775.57 km/s",short:"23万km/s"},textContent:"230,775.57 km/s"},
  ];
  const card = {
    classList:{toggle(name,value){assert.equal(name,"compact-values");compact=value;}},
    style:makeStyle(), querySelectorAll:()=>numbers, getBoundingClientRect:()=>({width}),
    cloneNode() {
      const style = makeStyle(), values = {style:makeStyle()};
      const probeNumbers = numbers.map(n=>({dataset:{...n.dataset},textContent:n.textContent}));
      return {
        classList:{remove(){}},
        style,setAttribute(){},
        querySelectorAll:()=>probeNumbers,
        querySelector:()=>values,
        getBoundingClientRect:()=>({height:width>=300||style.flexWrap==="nowrap"?27:38}),
        remove(){removed++;},
      };
    },
  };
  let closed = true;
  const summary = {closest:()=>closed ? {} : null, querySelectorAll:()=>[card],append(){probes++;}};
  const api = app({querySelector:s=>s==="#detailPanel"?{querySelector:()=>summary}:{},querySelectorAll:()=>[]});
  api.fitQualitySummary();
  assert.equal(probes, 0);
  closed = false;
  api.fitQualitySummary();
  assert.deepEqual(numbers.map(n=>n.textContent),numbers.map(n=>n.dataset.short));
  assert.equal(card.style.minHeight,"");
  assert.equal(compact,true);
  width=300;api.fitQualitySummary();
  assert.deepEqual(numbers.map(n=>n.textContent),numbers.map(n=>n.dataset.full));
  assert.equal(card.style.minHeight,"");
  assert.equal(compact,false);
  assert.equal(probes,removed);
});

test("empty results distinguish no favorites, search and filters without changing selection", () => {
  const list = { innerHTML: "" };
  const api = app({ querySelector: selector => selector === "#resultList" ? list : {}, querySelectorAll: () => [] });
  for (const [mode, query, favoritesOnly, favoriteIds, title, message] of [
    ["craft", "", false, [], "暂无蓝图", "当前筛选条件下没有匹配结果。"],
    ["dismantle", "", false, [], "暂无可拆解物品", "当前筛选条件下没有匹配结果。"],
    ["craft", "<untrusted>", false, [], "暂无蓝图", "当前搜索和筛选条件下没有匹配结果。"],
    ["craft", "", true, [], "暂无收藏", "当前收藏为空。"],
    ["dismantle", "", true, ["one"], "暂无可拆解物品", "当前筛选条件下没有匹配的收藏。"],
    ["craft", "query", true, ["one"], "暂无蓝图", "当前搜索和筛选条件下没有匹配结果。"],
  ]) {
    Object.assign(api.state, { mode, query, favoritesOnly, favorites: new Set(favoriteIds), filtered: [], selectedId: "unchanged" });
    api.renderResults();
    assert.ok(list.innerHTML.includes(`<h3>${title}</h3>`));
    assert.ok(list.innerHTML.includes(`<p>${message}</p>`));
    assert.doesNotMatch(list.innerHTML, /<untrusted>/);
    assert.equal(api.state.selectedId, "unchanged");
    assert.deepEqual([...api.state.favorites], favoriteIds);
  }
});

test("filter menus stay within phone and tablet edges without changing their width", () => {
  const api = app();
  for (const [width, left, right, expected] of [[320,214,358.25,-46.25],[390,249,393.25,-11.25],[820,659.4375,885,-73],[390,4,220,4],[320,64,288,0]]) {
    const values = [];
    const menu = { style: {setProperty: (key, value) => values.push([key, value])}, getBoundingClientRect: () => ({left, right}) };
    const select = { querySelector: (selector) => selector === ".filter-menu" ? menu : null, classList: {contains: () => true} };
    api.positionFilterMenu(select, width);
    assert.deepEqual(values, [["--filter-menu-offset", "0px"], ["--filter-menu-offset", `${expected}px`]]);
    assert.ok(left + expected >= 8);
    assert.ok(right + expected <= width - 8);
  }
  api.positionFilterMenu({querySelector:()=>null},320);
});

test("filter menus use available vertical space without changing the trigger or page layout", () => {
  const source = readFileSync(new URL("../assets/app.js", import.meta.url), "utf8").replace(/\nboot\(\);\s*$/, "");
  const context = { document: { querySelector: () => ({}), querySelectorAll: () => [] }, window: {innerHeight:568}, URL, URLSearchParams };
  runInNewContext(`${source}\nglobalThis.position = positionFilterMenu;`, context);
  for (const [top, bottom, expectedHeight, expectedTop] of [[500,534,220,"-226px"],[10,44,220,undefined],[270,304,256,"-262px"]]) {
    const style = {setProperty(){},removeProperty(key){delete this[key];}};
    const menu = {style,getBoundingClientRect:()=>({left:20,right:220,height:top===270?400:220})};
    const trigger = {getBoundingClientRect:()=>({top,bottom})};
    const select = {classList:{contains:()=>true},querySelector:(selector)=>selector===".filter-menu"?menu:trigger};
    context.position(select,320);
    assert.equal(style.maxHeight,`${expectedHeight}px`);
    assert.equal(style.top,expectedTop);
  }
});

test("mission systems retain all values and explicitly mark missing data", () => {
  const api = app();
  assert.equal(api.missionSystemLabels({ systems: ["Nyx", "Pyro", "Nyx"] }), "尼克斯 (Nyx) / 派罗 (Pyro)");
  assert.equal(api.missionSystemLabels({}), "星系未注明");
  assert.equal(api.missionSystemLabels({ systems: ["Unknown"] }), "Unknown");
});

test("same names do not merge separate contract IDs, pool items are deduplicated", () => {
  const api = app();
  const mission = { id: "one", title: "Same", debugName: "same", systems: ["Nyx"] };
  api.state.records = [{ id: "bp", sources: [{ poolId: "pool", missions: [mission, { ...mission, id: "two" }] }] }];
  api.initMissionRewards();
  assert.equal(api.state.missions.size, 2);
  assert.equal(api.state.rewardPools.get("pool").size, 1);
});

test("each mission renders only its explicit pools as one draw per pool, not all items awarded", () => {
  const api = app();
  const nyx = { id: "nyx", title: "Same title", systems: ["Nyx"] };
  const pyro = { id: "pyro", title: "Same title", systems: ["Pyro"] };
  const records = (count, poolId, mission) => Array.from({ length: count }, (_, index) => ({
    id: `${poolId}-${index}`, name: `${poolId}-${index}`, category: { id: "test", label: "Test" },
    stats: {}, sources: [{ poolId, missions: [mission] }],
  }));
  api.state.records = [...records(17, "easy", nyx), ...records(7, "hard", nyx), ...records(3, "unrelated", pyro)];
  api.state.selectedId = "hard-3";
  api.initMissionRewards();
  const html = api.renderMissionPools([{ id: "easy", chance: 1, trigger: "complete" },
    { id: "hard", chance: 0.5, trigger: "complete" }]);
  assert.match(html, /蓝图奖励池 1/);
  assert.match(html, /蓝图奖励池 2/);
  assert.match(html, /<strong>17 选 1<\/strong>/);
  assert.match(html, /<strong>7 选 1<\/strong>/);
  assert.match(html, /完成任务 · 池触发概率 100%/);
  assert.match(html, /池触发概率 50%/);
  assert.equal((html.match(/data-mission-blueprint=/g) || []).length, 24);
  assert.equal((html.match(/aria-current="true"/g) || []).length, 1);
  assert.match(html, /data-mission-blueprint="hard-3" aria-current="true"/);
  assert.doesNotMatch(html, /unrelated|范围未确认|单张掉率|1\/17/);
  assert.match(api.renderMissionPools([{ id: "easy" }]), /池触发概率未注明/);
  assert.doesNotMatch(api.renderMissionPools([{ id: "missing" }]), /0 选 1/);
});

test("source rows show systems and task IDs without implying item drop certainty", () => {
  const api = app();
  api.state.data.missionRewards.missions.one = { pools: [] };
  const html = api.renderSources({ sources: [{ missionCount: 1, missions: [{ id: "one", title: "<script>[LOCATION]</script>", systems: ["Nyx"], chance: 1, rewardUEC: 0 }] }] });
  assert.match(html, /data-mission-id="one"/);
  assert.match(html, /aria-haspopup="dialog" title="查看任务奖励"/);
  assert.match(html, /尼克斯 \(Nyx\)/);
  assert.doesNotMatch(html, /100%|奖励池触发/);
  assert.match(html, /&lt;script&gt;<span class="mission-placeholder">\[地点\]<\/span>&lt;\/script&gt;/);
  assert.doesNotMatch(html, /<script>/);
});

test("each source row puts its verified task type after systems, before faction, without guessing from names", () => {
  const api=app();
  const missions=[
    {id:"bounty",title:"Same task",systems:["Pyro"],missionType:"Bounty Hunter",factionZh:"猎头帮",rewardUEC:43250},
    {id:"mercenary",title:"Same task",systems:["Nyx","Stanton"],missionType:"Mercenary"},
    {id:"unknown",title:"Bounty Hunter Mission",systems:["Pyro"],missionType:""},
    {id:"new",title:"New task",missionType:"<New Type>"},
  ];
  for(const m of missions)api.state.data.missionRewards.missions[m.id]={};
  const html=api.renderSources({sources:[{missions}]});
  assert.match(html,/<b>派罗 \(Pyro\)<\/b> · <span class="source-mission-type">赏金猎人<\/span> · 猎头帮 · 43,250 aUEC/);
  assert.match(html,/<b>尼克斯 \(Nyx\) \/ Stanton<\/b> · <span class="source-mission-type">雇佣兵<\/span>/);
  assert.match(html,/Bounty Hunter Mission<\/strong> <small>· <b>派罗 \(Pyro\)<\/b> · <span class="source-mission-type">类型未注明<\/span>/);
  assert.match(html,/<span class="source-mission-type">&lt;New Type&gt;<\/span>/);
  assert.doesNotMatch(html,/<New Type>/);
  assert.equal((html.match(/class="source-mission-type"/g)||[]).length,4);
});

test("source pools share one compact task list, deduplicated by ID with twelve initial rows", () => {
  const api = app();
  const missions = Array.from({ length: 20 }, (_, i) => ({ id: `task-${i}`, title: "Same title", systems: ["Nyx"] }));
  for (const mission of missions) api.state.data.missionRewards.missions[mission.id] = { pools: [] };
  const record = { sources: [{ missions: missions.slice(0, 6) }, { missions: missions.slice(5) }] };
  assert.equal(api.recordMissions(record).length, 20);
  const html = api.renderSources(record);
  const [initial, rest] = html.split('<details class="source-more">');
  assert.equal((html.match(/class="source-item"/g) || []).length, 1);
  assert.equal((initial.match(/data-mission-id=/g) || []).length, 12);
  assert.equal((rest.match(/data-mission-id=/g) || []).length, 8);
  assert.match(rest, /展开全部 20 条任务/);
  assert.match(rest, /收起更多任务/);
  assert.doesNotMatch(html, /<details[^>]* open/);
});

test("mission source titles remove blueprint hints and color placeholders without trusting HTML or changing source data", () => {
  const api = app();
  api.state.data.missionRewards.missions.one = { pools: [] };
  const mission = {id:"one",title:"<script>[LOCATION][蓝图]</script>[目标][飞船][编号][位置]蓝图",systems:["Pyro"]};
  const html = api.renderSources({sources:[{missions:[mission]}]});
  assert.match(html, /&lt;script&gt;<span class="mission-placeholder">\[地点\]<\/span>&lt;\/script&gt;<span class="mission-placeholder">\[目标\]<\/span>/);
  assert.equal((html.match(/class="mission-placeholder"/g) || []).length, 5);
  assert.doesNotMatch(html, /\[蓝图\]|mission-blueprint-tag/);
  assert.match(mission.title, /\[蓝图\]/);
  assert.match(html, /<\/span>蓝图<\/strong>/);
  assert.match(html, /<b>派罗 \(Pyro\)<\/b>/);
  assert.doesNotMatch(html, /<script>/);
});

test("small task tails are shown directly, never hidden behind a two-row expansion", () => {
  const api = app();
  for (const count of [8, 10, 11, 12, 14, 15, 16, 96]) {
    const missions = Array.from({length: count}, (_, i) => ({id: `task-${i}`, title: `Task ${i}`}));
    for (const mission of missions) api.state.data.missionRewards.missions[mission.id] = {pools: []};
    const html = api.renderSources({sources: [{missions}]});
    if (count <= 15) {
      assert.doesNotMatch(html, /class="source-more"/);
      assert.equal((html.match(/data-mission-id=/g) || []).length, count);
    } else {
      assert.equal((html.split('<details class="source-more">')[0].match(/data-mission-id=/g) || []).length, 12);
      assert.match(html, /class="source-more"/);
    }
  }
});

test("search includes localized systems and the displayed task title", () => {
  const api = app();
  const text = api.recordSearchText({ name: "Radar", category: { id: "ship_component", label: "舰船组件" },
    zh: { name: "雷达", nameAliases: ["旧称"] },
    stats: {}, sources: [{ missions: [{ title: "Defend [LOCATION]", systems: ["Nyx"] }] }] });
  assert.match(text, /旧称/);
  assert.match(text, /尼克斯/);
  assert.match(text, /nyx/);
  assert.match(text, /defend\[地点\]/);
});

test("direct and grouped item rewards preserve quantities and ownership conditions", () => {
  const api = app();
  const html = api.renderMissionItems([{ name: "Rifle", amount: 2, awardOnlyToMissionOwner: true },
    { type: "weighted_choice", groups: [{ probability: 0.5, items: [{ name: "Magazine", amount: 20 }] }] }]);
  assert.match(html, /×2/);
  assert.match(html, /×20/);
  assert.match(html, /仅任务拥有者/);
  assert.match(html, /物品组合 1/);
  assert.match(html, /组合选择概率 50%/);
  assert.match(html, /作为一组一起发放/);
  assert.match(api.renderMissionItems([]), /暂无已记录/);
});

test("current reward returns to the existing detail without replacing the current search or filters", () => {
  let closeCount = 0;
  let onClick;
  const dialog = {
    addEventListener(name, listener) { if (name === "click") onClick = listener; },
    showModal() {}, close() { closeCount++; },
  };
  let mounted = false;
  const api = app({
    querySelector: selector => selector === ".mission-dialog" ? (mounted ? dialog : null) : {},
    querySelectorAll: () => [],
    body: { style: {}, insertAdjacentHTML() { mounted = true; } },
  });
  const record = { id: "selected" };
  Object.assign(api.state, { selectedId: record.id, records: [record], filtered: [record], query: "TS", favoritesOnly: true });
  api.state.missions.set("mission", { title: "A", systems: ["Nyx"] });
  api.state.data.missionRewards.missions.mission = { pools: [], items: [] };
  api.openMissionInfo("mission", {});
  onClick({ target: { closest: selector => selector === "[data-mission-blueprint]" ? { dataset: { missionBlueprint: record.id } } : null } });
  assert.equal(closeCount, 1);
  assert.equal(api.state.query, "TS");
  assert.equal(api.state.favoritesOnly, true);
});

test("mission dialog explains independent draws without hiding verified pools as unconfirmed", () => {
  let html = "";
  let shown = false;
  const dialog = { addEventListener() {}, querySelectorAll() { return []; }, showModal() { shown = true; } };
  const api = app({
    querySelector: (selector) => selector === ".mission-dialog" ? (html ? dialog : null) : {},
    querySelectorAll: () => [],
    body: { style: {}, insertAdjacentHTML: (_, value) => { html = value; } },
  });
  api.state.missions.set("mission", { title: "Same[蓝图]<script>", systems: ["Nyx"] });
  api.state.rewardPools.set("zero-weight", new Map());
  api.state.data.missionRewards.missions.mission = { pools: [
    { id: "first" }, { id: "second" }, { id: "zero", chance: 0 }, { id: "zero-weight" },
  ], items: [] };
  api.openMissionInfo("mission");
  assert.equal(shown, true);
  assert.match(html, /<h2 id="missionDialogTitle" tabindex="-1" autofocus>Same&lt;script&gt;<\/h2>/);
  assert.doesNotMatch(html, /<button[^>]*autofocus/);
  assert.doesNotMatch(html, /\[蓝图\]/);
  assert.match(html, /本任务含 2 个蓝图奖励池/);
  assert.equal((html.match(/class="mission-pool"/g) || []).length, 2);
  assert.match(html, /各池独立按对应条件及触发概率发放 1 张蓝图/);
  assert.match(html, /已集齐的池不再发放/);
  assert.match(html, /并非一次全部获得/);
  assert.match(html, /池触发概率不等于单张蓝图的掉率/);
  assert.match(html, /可能重复，集齐所需次数不确定/);
  assert.doesNotMatch(html, /范围未确认|非已确认掉落清单|<details/);
});

test("prerequisite and excluded mission titles remove blueprint hints and color placeholders without dropping conditions", () => {
  const api = app();
  const title = {title:"<task>[地点][蓝图]"};
  const html = api.renderMissionRequirements({requiredIntros:[title],linkedIntros:[title],completedContracts:{requiredCount:1,candidates:[title]},excludedContracts:{candidates:[title]}});
  assert.equal((html.match(/class="mission-placeholder"/g)||[]).length,4);
  assert.match(html, /&lt;task&gt;<span class="mission-placeholder">\[地点\]<\/span>/);
  assert.doesNotMatch(html, /\[蓝图\]/);
  assert.match(html, /前置任务 · 需完成 1 项/);
  assert.match(html, /完成后可能无法接取/);
  assert.doesNotMatch(html, /<task>/);
});

test("compact class-grade labels preserve verified classes without inventing a weapon class", () => {
  const api = app();
  for (const [itemClass, grade, expected] of [["Military",1,"军A"],["Stealth",1,"隐A"],["Industrial",3,"工C"],["Civilian",2,"民B"],["Competition",4,"竞D"],
    [undefined,1,""],["Unknown",2,""],["Military",null,"军"],[undefined,null,""]]) {
    assert.equal(api.recordClassGrade({flowcld:{itemClass},stats:{grade}}),expected);
  }
});

test("specific ship weapon types use the primary subtype and a verified family, never a generic laser cannon for every weapon", () => {
  const api=app();
  const weapon=(name,subtype,label,tags="")=>({name,category:{id:"ship_weapon",label:"舰船武器"},subtype,zh:{subtype:label},stats:{tags}});
  for(const [name,subtype,label,tags,expected] of [
    ["M7A Cannon","laser","激光","LaserCannon","激光加农炮"],
    ["Singe Cannon (S1)","tachyon","快子","BANU_TachyonCannon","快子加农炮"],
    ["Attrition-1 Repeater","laser","激光","LaserRepeater","激光速射炮"],
    ["Tigerstrike T-19P","ballistic","实弹","BallisticGatling","实弹加特林"],
    ["Dominance-1 Scattergun","laser","激光","ScatterGun","激光霰弹炮"],
    ["NN-13 Cannon","neutron","中子","NeutronCannon","中子加农炮"],
    ["Sledge I Mass Driver Cannon","ballistic","实弹","MassDriver","质量驱动炮"],
    ["FL-22 Cannon","laser","激光","DistortionCannon","激光加农炮"],
    ["Unknown Model","laser","激光","","激光"],
    ["Unknown Cannon","new-subtype","新类型","LaserCannon","新类型"],
  ]) {
    const record=weapon(name,subtype,label,tags);
    assert.equal(api.recordWeaponType(record),expected,name);
    assert.equal(api.recordType(record),expected,name);
  }
  assert.equal(api.recordWeaponType({name:"Laser Rifle",category:{id:"personal_weapon"},subtype:"rifle",zh:{subtype:"步枪"}}),"步枪");
});

test("reward and result summaries retain complete weapon types, escape text and omit bare grades", () => {
  const api=app();
  const cooler={name:"Cooler",category:{id:"ship_component",label:"舰船组件"},type:"cooler",stats:{size:1,grade:1},flowcld:{itemClass:"Stealth"}};
  assert.equal(api.recordSummary(cooler),"舰船组件 · 冷却器 · 隐A · S1");
  const weapon={name:"M7A Cannon",category:{id:"ship_weapon",label:"舰船武器"},manufacturer:"<Maker>",subtype:"laser",zh:{subtype:"激光"},stats:{size:5,grade:1,tags:"LaserCannon"}};
  const html=api.renderRecordSummary(weapon,true);
  assert.match(html,/<small class="weapon-summary"/);
  assert.match(html,/>舰船武器 · 激光加农炮 · S5 · &lt;Maker&gt;<\/small>/);
  assert.doesNotMatch(html,/data-summary-(?:full|short)/);
  assert.doesNotMatch(html,/ · A(?: 级)?(?: ·|&quot;|")/);
  assert.doesNotMatch(html,/<Maker>|军A/);
  assert.match(api.recordSearchText(weapon),/激光加农炮/);
  assert.match(api.recordSearchText(cooler),/隐a/);
});

test("long manufacturers cannot replace complete weapon types with generic ammunition labels", () => {
  const api=app();
  for(const [name,subtype,label,type] of [["Cannon","laser","激光","激光加农炮"],["Repeater","laser","激光","激光速射炮"],["Gatling","ballistic","实弹","实弹加特林"]]) {
    const record={name,subtype,zh:{subtype:label},category:{id:"ship_weapon",label:"舰船武器"},manufacturer:"Very long manufacturer ".repeat(8),stats:{size:2}};
    assert.match(api.renderRecordSummary(record,true),new RegExp(`>舰船武器 · ${type} · S2 · Very long`));
    assert.equal(api.recordSummary(record),`舰船武器 · ${type} · S2`);
  }
});

test("manufacturing specification types distinguish components, weapons, armor slots and ammunition without name guesses", () => {
  const api=app();
  for(const [record,expected] of [
    [{category:{id:"ship_component"},type:"quantumdrive"},"量子驱动"],
    [{category:{id:"ship_weapon"},name:"Repeater",subtype:"laser",zh:{subtype:"激光"}},"激光速射炮"],
    [{category:{id:"ship_weapon"},name:"Unknown",subtype:"laser",zh:{subtype:"激光"}},"激光"],
    [{category:{id:"personal_weapon"},subtype:"smg",zh:{subtype:"冲锋枪"}},"冲锋枪"],
    [{category:{id:"personal_weapon"},subtype:"sniper"},"狙击步枪"],
    [{category:{id:"personal_weapon"},subtype:"shotgun"},"霰弹枪"],
    [{category:{id:"armor"},type:"armour",zh:{type:"护甲"},stats:{attachType:"Char_Armor_Helmet",zh:{attachType:"头盔"}}},"头盔"],
    [{category:{id:"armor"},type:"armour",zh:{type:"护甲"},stats:{attachType:"Char_Armor_Torso",zh:{attachType:"胸甲"}}},"胸甲"],
    [{category:{id:"armor"},type:"armour",stats:{attachType:"Char_Clothing_Feet",zh:{attachType:"角色服装脚"}}},"鞋履"],
    [{category:{id:"armor"},type:"armour",zh:{type:"护甲"},stats:{attachType:"Unknown_Internal_Slot"}},"护甲"],
    [{category:{id:"weapon_attachment"},type:"ammo",subtype:"ballistic",zh:{subtype:"实弹"}},"实弹弹药"],
    [{category:{id:"weapon_attachment"},type:"ammo",subtype:"unknown"},"弹药"],
    [{category:{id:"other"},type:"unknown",zh:{type:"未知"},name:"Laser Cannon Helmet"},"未知"],
  ]) assert.equal(api.recordSpecificationType(record),expected);
});

test("manufacturing specifications retain only approved fields, exact unit time and known class grades", () => {
  const api=app();
  const record={category:{id:"ship_component",label:"舰船组件"},type:"cooler",stats:{size:0,componentClass:"Stealth",grade:3},tiers:[{craftTimeSeconds:570}],sources:[{missions:[{missionType:"Refueling"}]}]};
  assert.equal(JSON.stringify(api.manufacturingSpecifications(record)),JSON.stringify([
    ["分类","舰船组件"],["类型","冷却器"],["尺寸","S0"],["等级","隐形C"],["单件制作耗时","9 分 30 秒"]
  ]));
  for (const [name,full,compact] of [["Military","军用C","军C"],["Industrial","工业C","工C"],["Civilian","民用C","民C"],["Competition","竞赛C","竞C"]]) {
    record.stats.componentClass=name;
    assert.equal(api.manufacturingSpecifications(record).find(([label])=>label==="等级")[1],full);
    assert.equal(api.recordClassGrade(record),compact);
  }
  record.stats.componentClass=null;
  assert.ok(!api.manufacturingSpecifications(record).some(([label])=>label==="等级"));
  assert.equal(api.recordClassGrade(record,true),"");
  record.tiers[0].craftTimeSeconds=0;record.sources=[];
  assert.equal(api.manufacturingSpecifications(record).find(([label])=>label==="单件制作耗时")[1],"0 秒");
  assert.ok(!api.manufacturingSpecifications(record).some(([label])=>label==="任务类型"));
  delete record.tiers;
  assert.equal(api.manufacturingSpecifications(record).find(([label])=>label==="单件制作耗时")[1],"未知");
});

test("requirements keep optional entry points, distinct locations, false flags and zero XP", () => {
  const api = app();
  api.state.data.missionRewards.locations = { site: { name: "Checkmate", nameZh: "死局空间站", system: "Pyro", systemZh: "派罗" } };
  const req = { minStanding: { name: "Neutral", nameZh: "中立", minReputation: 0, includeWhenSharing: false },
    canBeShared: true, illegal: false, onceOnly: false, hasPersonalCooldown: true, personalCooldownTime: 45,
    linkedIntros: [{ title: "Establishing Security", titleZh: "建立安全保障" }],
    regions: [{ name: "RegionA", system: "Pyro", locations: ["site"] }], missionLocations: ["site"] };
  const html = api.renderMissionRequirements(req);
  assert.match(html, /<details class="mission-requirements">/);
  assert.doesNotMatch(html, /<details[^>]* open/);
  assert.equal(html.match(/中立/g).length, 1);
  assert.match(html, /该级起始 0 XP · 不限制共享接收者/);
  assert.doesNotMatch(html, /<summary>接取条件与地点/);
  assert.match(html, /派系入门（非必需）/);
  assert.doesNotMatch(html, /必需入门任务/);
  assert.match(api.renderMissionTags({}, req), /合法任务/);
  assert.match(html, /非一次性任务/);
  assert.match(html, /45 分钟/);
  assert.match(html, /派罗区域 A/);
  assert.match(html, /任务执行候选地点/);
  assert.match(html, /死局空间站 · 派罗/);
  assert.match(api.renderMissionRequirements(null), /接取条件未记录/);
});

test("mission links contain only contract identity and labels keep unknown flags absent", () => {
  const api = app();
  assert.equal(api.shareUrl({mission: "a&b"}), "https://example.test/#mission=a%26b");
  assert.equal(api.renderMissionTags({}, {}), "");
  const html = api.renderMissionTags({missionType:"Mercenary"}, {illegal:true, canBeShared:false, hideInMobiGlas:true, board:{kind:"career",name:"Contracts"}});
  assert.match(html, /雇佣兵.*非法任务.*公会面板.*不可共享/);
  assert.doesNotMatch(html, /<button/);
});

test("the same region and mission destinations share a list only on a complete match", () => {
  const api = app();
  const site = {name:"Site", system:"Pyro", type:"Station"};
  const locations = api.state.data.missionRewards.locations = {one:site, two:{...site}};
  const req = {regions:[{name:"RegionB", system:"Pyro", locations:["one"]}], missionLocations:["two"]};
  const html = api.renderMissionPlaces(req);
  assert.match(html, /区域覆盖及任务候选地点/);
  assert.equal(html.match(/<li>/g).length, 1);
  locations.two.type = "Planet";
  assert.equal(api.renderMissionPlaces(req).match(/<li>/g).length, 2);
});

test("mission access keeps the terminal and reputation without claiming wrist exclusivity", () => {
  const api = app();
  const rank = {name:"Neutral",nameZh:"中立",minReputation:0,owners:[{name:"安保公司"}]};
  const req = {board:{kind:"career",name:"公会合约"},hideInMobiGlas:false,minStanding:rank,maxStanding:rank,
    additionalStandings:[{owner:{name:"独立公会"},minStanding:{name:"新秀"},maxStanding:{name:null,minReputation:800}}],
    descriptionZh:"<script>[目标]"};
  const html = api.renderMissionRequirements(req);
  assert.match(html, /接取地点.*公会大厅.*接取终端.*公会合约/);
  assert.doesNotMatch(html, /接取方式|手环/);
  assert.match(html, /<summary>声望明细<\/summary>/);
  assert.equal(html.match(/中立/g).length,1);
  assert.doesNotMatch(html, /mobiGlas|<script>/);
  assert.match(html, /安保公司.*仅限 中立.*独立公会.*最低 新秀/);
  assert.match(html, /等级未注明 · 该级起始 800 XP/);
  assert.match(html, /&lt;script&gt;<span class="mission-placeholder">\[目标\]/);
});

test("pickup badges use the contract board and distinguish absent data from explicit nulls", () => {
  const api = app();
  const missions = api.state.data.missionRewards.missions;
  const board = {id:"new", kind:"career", name:"<Guild>", reach:{name:"Global"}};
  const cases = [
    {board,hideInMobiGlas:true}, {board,hideInMobiGlas:false}, {board},
    {board:{id:"n",kind:"notice"},hideInMobiGlas:true},
    {board:{id:"b",kind:"unknown"},hideInMobiGlas:true},
    {board:{id:"missing"}}, {board:null, parentId:null, hideInMobiGlas:false},
    {parentId:"p",board:null,hideInMobiGlas:false}, {hideInMobiGlas:true}, {hideInMobiGlas:false}, {},
    {board:null,parentId:null}, {board:null,parentId:null,hideInMobiGlas:true},
    {board:null,hideInMobiGlas:false}, {parentId:null,hideInMobiGlas:false},
    {board:{id:"future",kind:"future"},parentId:null,hideInMobiGlas:false},
  ];
  api.state.missions.set("p",{title:"主合同"});
  const sources = cases.map((req,i) => {
    const id = String(i);
    missions[id] = {requirements:req,pools:[{id:"p",trigger:"complete",chance:1}],items:[]};
    const source = {id, title:"Same", systems:["Nyx"], missionType:"Mercenary"};
    const html = api.renderMissionRequirements(req);
    const tags = api.renderMissionTags(source,req);
    assert.equal(tags.includes("公会面板"), i<3);
    assert.equal(tags.includes("个人合约板"), i===3);
    assert.equal(tags.includes("手环接取"), i===6);
    assert.equal(tags.includes("子任务"), i===7);
    assert.equal(html.includes("接取终端"), i<3);
    assert.doesNotMatch(html, /手环|接取方式|关联终端/);
    assert.doesNotMatch(html+tags, /<Guild>|Nyx I|全球|手环查找|不保证|未确认|未注明具体站点/);
    if (i===0) assert.match(html, /公会大厅.*&lt;Guild&gt;.*任务范围.*全星球/);
    if (req.parentId) assert.match(html, /主任务.*主合同/);
    return source;
  });
  const html = api.renderSources({sources:[{missions:sources}]});
  assert.doesNotMatch(html,/data-source-variants=|手环/);
  assert.equal(html.match(/class="source-channel /g).length,4);
  assert.match(html,/data-mission-id="0"[^]*?公会面板/);
  api.state.data.missionRewards.locations = {a:{name:"Station"}};
  assert.match(api.renderMissionRequirements({board,acceptLocations:["a"]}), /接取地点.*Station/);
});

test("a guild guide is not a pickup restriction; explicit locations and new snapshots take priority", () => {
  const api = app();
  const data = api.state.data;
  data.version = data.missionRewards.version = "8.2.1-live.1";
  data.missionRewards.locations = {
    body:{type:"Planet",name:"Nova II",nameZh:"新星 II",system:"Nova"},
    end:{name:"Target site"}, station:{name:"Station"}, gate:{name:"Gate"}, port:{name:"Port"},
  };
  const board = {kind:"career",nameZh:"运输合约",hallGuide:"body"};
  const req = {board,issuer:{name:"<Fleet>"},missionLocations:["end"],regions:[{name:"Nova",locations:["body"]}]};
  const render = () => api.renderMissionRequirements(req);
  for (const [name,label] of [["Global","全星球 · 各公会大厅均可接取"],["Local","本地限定"],
                              ["Regional","区域限定"],["Intra-System","星系范围"],["Other","其他范围"]]) {
    board.reach = {name, nameZh:name === "Other" ? "其他范围" : ""};
    const html = render();
    assert.match(html,/接取地点.*新星 II（Nova II）地表公会大厅.*接取终端.*运输合约.*→ &lt;Fleet&gt;.*任务范围/);
    assert.ok(html.includes(label));
    assert.equal(html.includes("各公会大厅均可接取"),name === "Global");
    assert.doesNotMatch(html,/接取区域|手环|<Fleet>/);
    assert.match(html,/区域覆盖地点[^]*任务执行候选地点[^]*Target site/);
  }
  board.reach = {name:"Global"};
  req.acceptLocations = ["station"];
  assert.match(render(),/接取地点.*Station.*接取终端/);
  assert.doesNotMatch(render(),/公会大厅/);
  req.acceptLocations.push("gate", "port");
  assert.match(render(),/3 处位置限制[^]*接取位置条件[^]*Station.*Gate.*Port/);
  delete req.acceptLocations;
  data.version = "8.3.0-live.2";
  assert.doesNotMatch(render(),/地表公会大厅|各公会大厅均可接取/);
  delete board.reach;
  assert.doesNotMatch(render(),/任务范围/);
});

test("new contracts follow the board across systems without inventing a fixed pickup location", () => {
  const api = app();
  const req = {board:{kind:"career",id:"new-guild",nameZh:"新公会合约"},parentId:null,
    hideInMobiGlas:true,illegal:false,canBeShared:true};
  const mission = {id:"new-contract", title:"New", systems:[], missionType:"Mercenary"};
  const record = {id:"new-blueprint",name:"New",category:{id:"other",label:"其他"},stats:{},
    sources:[{poolId:"pool",missions:[mission]}]};
  api.state.data.missionRewards.missions[mission.id] = {requirements:req,pools:[]};
  assert.equal(api.missionSystemLabels(mission),"");
  assert.doesNotMatch(api.recordSearchText(record), /星系未注明|尼克斯/);
  assert.match(api.renderSources(record), /<small>· <span class="source-mission-type">雇佣兵<\/span>.*公会面板/);
  assert.doesNotMatch(api.renderSources(record), /星系未注明|尼克斯|<b><\/b>|·\s*·/);
  assert.match(api.renderMissionRequirements(req), /公会大厅.*接取终端.*新公会合约/);
  assert.match(api.renderMissionTags(mission,req), /合法任务.*公会面板.*可共享/);
  mission.systems = ["Pyro","New System"];
  assert.match(api.renderSources(record), /派罗 \(Pyro\) \/ New System.*公会面板/);
  assert.match(api.recordSearchText(record), /派罗/);
  req.board = null;
  req.hideInMobiGlas = false;
  mission.systems = [];
  assert.match(api.renderMissionTags(mission,req), /合法任务.*tag-wrist">手环接取<\/span>.*可共享/);
  assert.doesNotMatch(api.renderMissionRequirements(req)+api.renderSources(record), /公会面板|新公会|手环|接取方式/);
  assert.match(api.renderSources(record), /星系未注明/);
});

test("cross-system regions use verified star names in the summary and expanded list", () => {
  const api = app();
  const locations = api.state.data.missionRewards.locations = {
    a:{type:"Star",name:"Stanton",system:"Stanton",nameZh:"斯坦顿",systemZh:"斯坦顿"},
    b:{type:"Star",name:"Nyx",system:"Nyx",nameZh:"尼克斯",systemZh:"尼克斯"},
  };
  const req = {regions:[{name:"StantonAndNyx",locations:["a","b"]}],missionLocations:["a","b"]};
  const html = api.renderMissionRequirements(req);
  assert.equal(html.match(/斯坦顿 \/ 尼克斯/g).length,2);
  assert.doesNotMatch(html,/StantonAndNyx|斯坦顿 · 斯坦顿|尼克斯 · 尼克斯/);
  locations.b.type = "Station";
  assert.doesNotMatch(api.renderMissionRequirements(req), /斯坦顿 \/ 尼克斯|StantonAndNyx/);
  req.regions[0].nameZh = "本地名称";
  assert.match(api.renderMissionRequirements(req), /本地名称/);
});

test("base stats preserve exact units and escape labels, while dismantling includes items", () => {
  const api = app();
  const html = api.renderBaseStats({ baseStats: [{ id: "speed", label: "<speed>", value: 1234.5, unit: "m/s", digits: 1 }], baseStatNotes: ["<note>"] });
  assert.match(html, /Q500 基准/);
  assert.match(html, /<details class="detail-section base-stats">/);
  assert.doesNotMatch(html, /<details[^>]*\bopen\b/);
  assert.match(html, /1,234.5 m\/s/);
  assert.match(html, /&lt;speed&gt;/);
  assert.doesNotMatch(html, /<note>/);
  assert.match(api.renderDismantle({ dismantle: { outputs: [{ name: "Eye", kind: "item", quantity: 2 }] } }), /资源与物品/);
});

test("primary class and task types cannot be replaced by a conflicting legacy calibration", () => {
  const api = app();
  const record = {stats:{componentClass:"Industrial",grade:3}, flowcld:{itemClass:"Military",rewardMissionTypes:["Other"]},
    sources:[{missions:[{id:"m",missionType:"Refueling"}]}]};
  assert.equal(api.recordClassGrade(record),"工C");
  assert.equal(api.recordComponentClass(record),"工业");
  assert.equal(api.recordMissionTypes(record)[0].label,"加油");
  record.stats.componentClass=null;
  assert.equal(api.recordClassGrade(record),"");
  record.stats.componentClass="Laser";
  assert.equal(api.recordComponentClass(record),"");
});

test("planner validates storage, aggregates quantities and time, preserves choice and quality boundaries", () => {
  const api = app();
  assert.equal(api.validPlan({}).length,0);
  assert.equal(api.validPlan([{recordId:"a",quantity:0},{recordId:"a",quantity:2},{recordId:"a",quantity:3},{recordId:"b",quantity:1.5}]).length,1);
  const record = {id:"a",name:"A",tiers:[{craftTimeSeconds:15,slots:[{name:"Frame",options:[{kind:"resource",name:"Iron",quantity:.03,minQuality:500},{kind:"resource",name:"Gold",quantity:.02,minQuality:500}]},
    {name:"Eye",options:[{kind:"item",name:"Eye",quantity:2}]}]}]};
  let totals=api.planTotals([{recordId:"a",quantity:2,choices:{0:1}}],[record]);
  assert.equal(totals.seconds,30);
  assert.equal(totals.materials[0].name,"Gold");assert.equal(totals.materials[0].quantity,.04);
  assert.equal(totals.materials[1].quantity,4);
  assert.equal(totals.warnings.length,0);
  totals=api.planTotals([{recordId:"a",quantity:1,choices:{0:9}},{recordId:"missing",quantity:1}],[record]);
  assert.equal(totals.warnings.length,2);
  assert.equal(totals.materials.length,1);
  assert.equal(api.formatTime(0),"0 秒");
});

test("planner explains aggregate amounts and separates quality, quantities and units", () => {
  const api=app();
  api.state.records=[{id:"a",name:"<unsafe>",tiers:[{craftTimeSeconds:630,slots:[
    {name:"Shell",options:[{kind:"resource",name:"Savrilium",nameZh:"萨维里金属",quantity:.16,minQuality:1}]},
    {name:"Coolant",options:[{kind:"resource",name:"Pressurized Ice",quantity:.16,minQuality:1}]},
    {name:"Pump",options:[{kind:"resource",name:"Borase",quantity:.1,minQuality:1}]},
    {name:"Item",options:[{kind:"item",name:"Part",quantity:2,minQuality:0}]},
    {name:"Unknown",options:[{kind:"item",name:"Unknown quality",quantity:1}]},
  ]}]}];
  api.state.craftPlan=[{recordId:"a",quantity:2,choices:{}}];
  const html=api.renderPlanBody();
  assert.match(html,/计划制作<\/span><strong>2 <small>件/);
  assert.match(html,/清单总耗时<\/span><strong>21 分钟/);
  assert.match(html,/材料与耗时均按清单内全部物品及数量合计/);
  assert.match(html,/不含排队/);
  for(const label of ["材料", "品质要求", "所需总量"])assert.ok(html.includes(`scope="col">${label}</th>`));
  assert.match(html,/<td>至少 <strong class="plan-quality-value">1<\/strong><\/td><td><strong class="plan-amount-value">0\.32<\/strong> <span>SCU<\/span>/);
  assert.match(html,/<td>至少 <strong class="plan-quality-value">1<\/strong><\/td><td><strong class="plan-amount-value">0\.2<\/strong> <span>SCU<\/span>/);
  assert.match(html,/<td>至少 <strong class="plan-quality-value">0<\/strong><\/td><td><strong class="plan-amount-value">4<\/strong> <span>件<\/span>/);
  assert.match(html,/<td>未注明<\/td><td><strong class="plan-amount-value">2<\/strong> <span>件<\/span>/);
  assert.match(html,/&lt;unsafe&gt;/);
  assert.match(html,/data-plan-step="-1"/);
  assert.match(html,/data-plan-step="1"/);
  api.state.craftPlan[0].quantity=1;
  assert.match(api.renderPlanBody(),/data-plan-step="-1"[^>]* disabled/);
  api.state.craftPlan[0].quantity=9999;
  assert.match(api.renderPlanBody(),/data-plan-step="1"[^>]* disabled/);
  assert.doesNotMatch(html,/<unsafe>|plan-time|dismantle-output-list|资源 · 最低品质/);
  api.state.planSaved=false;
  assert.match(api.renderPlanBody(),/浏览器存储不可用，仅本次会话保留/);
});

test("empty or unavailable plans remain explicit without fabricating material totals", () => {
  const api=app();
  api.state.craftPlan=[];
  let html=api.renderPlanBody();
  assert.match(html,/清单为空/);
  assert.match(html,/暂无材料/);
  assert.match(html,/data-clear-plan disabled/);
  assert.doesNotMatch(html,/class="plan-material-table"/);
  api.state.craftPlan=[{recordId:"missing",quantity:3,choices:{}}];
  html=api.renderPlanBody();
  assert.match(html,/class="plan-warning">当前版本未收录：missing/);
  assert.match(html,/data-remove-plan/);
});

test("planner reading order prioritizes planned items and materials before secondary totals", () => {
  const api=app();
  api.state.records=[{id:"snow",name:"SnowBlind",tiers:[{craftTimeSeconds:630,slots:[{name:"Shell",options:[{kind:"resource",name:"Savrilium",quantity:.16,minQuality:1}]}]}]}];
  api.state.craftPlan=[{recordId:"snow",quantity:2,choices:{}}];
  const html=api.renderPlanBody();
  assert.ok(html.indexOf('class="plan-list"')<html.indexOf('class="detail-section plan-material-section"'));
  assert.ok(html.indexOf('class="plan-material-table"')<html.indexOf('class="plan-summary"'));
  assert.ok(html.indexOf('class="plan-summary"')<html.indexOf('class="plan-toolbar"'));
  assert.equal((html.match(/class="plan-explanation"/g)||[]).length,1);
  assert.match(html,/清单总耗时<\/span><strong>21 分钟/);
});

test("planner shows per-item unit time left of quantity without multiplying it by the count", () => {
  const api=app();
  api.state.records=[
    {id:"snow",name:"SnowBlind",tiers:[{craftTimeSeconds:630,slots:[]}]},
    {id:"part",name:"Part",tiers:[{craftTimeSeconds:90,slots:[]}]},
  ];
  api.state.craftPlan=[{recordId:"snow",quantity:2,choices:{}},{recordId:"part",quantity:3,choices:{}}];
  let html=api.renderPlanBody();
  assert.match(html,/class="plan-unit-time"><span>单件耗时<\/span><span>10 分 30 秒<\/span><\/div>\s*<div class="plan-quantity"/);
  assert.match(html,/class="plan-unit-time"><span>单件耗时<\/span><span>1 分 30 秒<\/span>/);
  assert.match(html,/清单总耗时<\/span><strong>25 分 30 秒/);
  api.state.craftPlan[0].quantity=4;
  html=api.renderPlanBody();
  assert.match(html,/单件耗时<\/span><span>10 分 30 秒/);
  assert.match(html,/清单总耗时<\/span><strong>46 分 30 秒/);
  for(const time of [undefined,null,-1,Infinity,"630",0]) {
    api.state.records[0].tiers[0].craftTimeSeconds=time;
    const expected=time===0?"0 秒":"未知";
    assert.ok(api.renderPlanBody().includes(`单件耗时</span><span>${expected}</span>`));
  }
  api.state.craftPlan=[{recordId:"missing",quantity:2,choices:{}}];
  assert.match(api.renderPlanBody(),/单件耗时<\/span><span>未知/);
});

test("planner appends category, specific component or weapon type, size and verified class-grade metadata", () => {
  const api=app();
  api.state.records=[
    {id:"military",name:"Military",category:{id:"ship_component",label:"舰船组件"},type:"powerplant",stats:{size:0,componentClass:"Military",grade:1}},
    {id:"stealth",name:"SnowBlind",category:{id:"ship_component",label:"舰船组件"},type:"cooler",stats:{size:1,componentClass:"Stealth",grade:1}},
    {id:"weapon",name:"Weapon Cannon",category:{id:"ship_weapon",label:"舰船武器"},subtype:"laser",zh:{subtype:"激光"},stats:{size:5,grade:1}},
    {id:"partial",name:"Partial",category:{label:"<unsafe>"},stats:{size:""}},
    {id:"empty",name:"Empty"},
  ];
  api.state.craftPlan=api.state.records.map(r=>({recordId:r.id,quantity:1,choices:{}}));
  const html=api.renderPlanBody();
  for(const text of ["舰船组件 · 电源 · S0 · 军A","舰船组件 · 冷却器 · S1 · 隐A","舰船武器 · 激光加农炮 · S5","&lt;unsafe&gt;"]) {
    assert.ok(html.includes(`<small class="plan-item-meta">（${text}）</small>`));
  }
  assert.equal((html.match(/class="plan-item-meta"/g)||[]).length,4);
  assert.doesNotMatch(html,/<unsafe>|Sundefined|Snull|S ·|未知尺寸|S5 · (?:军)?A/);
  api.state.craftPlan=[{recordId:"unavailable",quantity:1,choices:{}}];
  assert.doesNotMatch(api.renderPlanBody(),/class="plan-item-meta"/);
});

test("quality controls preserve the original compact slider and expose only a constrained numeric value", () => {
  const api=app();
  const html=api.renderMaterialQuality({id:"a"},{name:"<frame>",options:[{minQuality:600}],modifiers:[{propertyKey:"x",propertyName:"X",startQuality:0,endQuality:1000,modifierAtStart:.8,modifierAtEnd:1.2}]},0);
  assert.match(html,/data-quality-number/);
  assert.match(html,/min="600" max="1000" step="1" value="" placeholder="600"/);
  assert.match(html,/data-confirmed="false"/);
  assert.match(html,/style="--quality-digits: 3"><span>品质<\/span>/);
  assert.match(html,/<div class="quality-number"/);
  assert.doesNotMatch(html,/<label/);
  assert.match(html,/点击输入品质 · 600–1000/);
  assert.match(html,/aria-describedby="qualityHint-a:0"/);
  assert.doesNotMatch(html,/data-quality-preset/);
  assert.doesNotMatch(html,/<frame>/);
  api.state.qualityConfirmed["a:0"] = true;
  api.state.qualityValues["a:0"] = 750;
  const edited = api.renderMaterialQuality({id:"a"},{options:[{minQuality:600}],modifiers:[{propertyKey:"x"}]},0);
  assert.match(edited,/value="750" placeholder="750"/);
  assert.match(edited,/data-confirmed="true"/);
});

test("share URLs are bounded to the current origin and contain only blueprint and mode", () => {
  const api=app();
  const url=new URL(api.blueprintShareUrl("a&b","dismantle"));
  assert.equal(url.origin,"https://example.test");assert.equal(url.search,"");
  const params=new URLSearchParams(url.hash.slice(1));
  assert.equal(params.get("blueprint"),"a&b");assert.equal(params.get("mode"),"dismantle");
});

test("signal entries distinguish shared per-rock readings and expose keyboard-accessible buttons", () => {
  const api=app();
  const {button, panel}=api.renderLocationSignals({en:"<location>",signals:[{mode:"fps",primaryMaterialZh:"宝石",shared:true,base:3000,values:[3000],clusterKnown:true,clusterCounts:[10,11]}]}, "Hadanite", 3);
  const html = button + panel;
  assert.match(html,/type="button" class="mineral-signal-badge"/);
  assert.match(button,/aria-expanded="false" aria-pressed="false" aria-controls="mineralSignal-3"/);
  assert.match(button,/aria-haspopup="dialog"/);
  assert.match(panel,/<template id="mineralSignal-3-content">/);
  assert.match(panel,/aria-label="单矿：3,000"><b>3,000<\/b>/);
  assert.match(html,/扫描信号/);assert.match(html,/多种矿物信号相同，按单矿计。/);
  assert.doesNotMatch(html,/同类共通|不按矿簇数量叠加/);
  assert.doesNotMatch(html,/33,000|10 块|11 块|伴生|产出权重|<location>|role="tooltip"/);
});

test("mixed signals keep the primary signature, prioritize the searched primary, and pair actual counts", () => {
  const api = app();
  api.state.mineralLocations.materials.Copper = {nameZh: "铜"};
  const location = {en: "Pyro I", signals: [
    {mode: "ship", primaryMaterial: "Tin", primaryMaterialZh: "锡", base: 4195, clusterKnown: true, clusterCounts: [4, 6], values: [16780, 25170]},
    {mode: "ship", primaryMaterial: "Copper", primaryMaterialZh: "铜", base: 4240, clusterKnown: true, clusterCounts: [4, 5, 6], values: [16960, 21200, 25440]},
  ]};
  const before = JSON.stringify(location);
  const {panel} = api.renderLocationSignals(location, "Copper", 0);
  assert.ok(panel.indexOf("铜为主矿") < panel.indexOf("锡为主矿，伴生铜"));
  assert.doesNotMatch(panel, /舰采矿体|舰采 ·/);
  assert.match(panel,/aria-label="4 块：16,960"><b>16,960<\/b>/);
  assert.match(panel,/aria-label="5 块：21,200"><b>21,200<\/b>/);
  assert.match(panel,/aria-label="6 块：25,170"><b>25,170<\/b>/);
  assert.doesNotMatch(panel,/矿簇配置|mineral-cluster-counts/);
  assert.equal((panel.match(/混合矿体使用主矿信号/g) || []).length, 1);
  assert.ok(panel.indexOf('class="mineral-signal-note"') > panel.lastIndexOf('class="mineral-signal-values"'));
  assert.equal(JSON.stringify(location), before);
  assert.equal(api.renderLocationSignals({en: "Empty"}, "Copper", 1).button, "");
});

test("mineral filters preserve exact system and parent context and separate generic templates", () => {
  const api = app();
  const info = {hasReliableLocations: true, locations: {
    starSystems: [{en: "Pyro", zh: "派罗"}],
    planets: [{en: "Pyro I", systemEn: "Pyro", precision: "area", locationType: "planet"}],
    moons: [{en: "Arial", zh: "艾瑞尔", systemEn: "Stanton", systemZh: "斯坦顿", parentEn: "Hurston", parentZh: "赫斯顿", precision: "area"}],
    lagrangePoints: [{en: "Lagrange B", systemEn: "Stanton", precision: "template"}],
  }};
  assert.deepEqual(Array.from(api.mineralSystems(info), system => system.en), ["Pyro", "Stanton"]);
  assert.match(api.renderMineralSystems(info), /data-mineral-system="all" aria-pressed="true"/);
  const pyro = api.renderMineralLocationGroups(info, "Copper", "Pyro");
  assert.match(pyro, /Pyro I/); assert.doesNotMatch(pyro, /Arial|Lagrange B|通用区域模板/);
  const stanton = api.renderMineralLocationGroups(info, "Copper", "Stanton");
  assert.match(stanton, /斯坦顿 \(Stanton\) › 赫斯顿 \(Hurston\)/);
  assert.match(stanton, /<details class="mineral-location-group mineral-template-group"><summary>通用区域模板/);
  assert.doesNotMatch(stanton, /Pyro I|HUR-L1/);
  const onlyTemplates = api.renderMineralLocationGroups({hasReliableLocations: true, locations: {lagrangePoints: info.locations.lagrangePoints}}, "Copper");
  assert.match(onlyTemplates, /mineral-template-group" open/);
  assert.match(api.renderMineralLocationGroups({hasReliableLocations: true, locations: {starSystems: [{en: "Pyro"}]}}, "Copper"), /仅提供星系范围/);
});

test("mineral location and mixed-material labels escape untrusted text", () => {
  const api = app();
  api.state.mineralLocations.materials["<material>"] = {nameZh: "<铜>"};
  const {button, panel} = api.renderLocationSignals({en: '<location>"', signals: [{mode: "ship", primaryMaterial: "<Tin>", values: [100]}]}, "<material>", 9);
  assert.match(button, /&lt;location&gt;&quot;/);
  assert.match(panel, /&lt;Tin&gt;为主矿，伴生&lt;铜&gt;/);
  assert.doesNotMatch(button + panel, /<location>|<Tin>|<铜>/);
});

test("signal popovers prefer side lanes and reflow before covering any visible trigger column", () => {
  const api = app();
  const bounds = {left: 30, right: 730, top: 100, bottom: 650};
  const size = {width: 360, height: 200};
  assert.equal(JSON.stringify(api.mineralSignalBounds({left: 322, right: 360, top: 120, bottom: 144}, size, bounds)), JSON.stringify({left: 368, top: 120}));
  assert.equal(JSON.stringify(api.mineralSignalBounds({left: 692, right: 730, top: 580, bottom: 604}, size, bounds)), JSON.stringify({left: 324, top: 450}));
  const shortBounds = {...bounds, bottom: 350};
  assert.equal(JSON.stringify(api.mineralSignalBounds({left: 680, right: 718, top: 200, bottom: 224}, size, shortBounds)), JSON.stringify({left: 312, top: 150}));
  assert.equal(JSON.stringify(api.mineralSignalBounds({left: 40, right: 78, top: 200, bottom: 224}, size, shortBounds)), JSON.stringify({left: 86, top: 150}));
  assert.equal(JSON.stringify(api.mineralSignalBounds({left: 342, right: 380, top: 200, bottom: 224}, size, shortBounds)), JSON.stringify({left: 388, top: 150, maxWidth: 342}));
  const neighbors=[{left:330,right:368,top:160,bottom:184},{left:680,right:718,top:300,bottom:324}];
  assert.equal(JSON.stringify(api.mineralSignalBounds({left:680,right:718,top:200,bottom:224},size,bounds,neighbors)),JSON.stringify({left:376,top:200,maxWidth:296}));
});

test("signal placement stays bounded and separated for narrow, short and large content cases", () => {
  const api = app();
  for (const width of [280, 350, 700, 1500]) for (const height of [160, 250, 550]) {
    const bounds = {left: 20, right: 20 + width, top: 80, bottom: 80 + height};
    for (const x of [20, 20 + width / 2 - 19, bounds.right - 38]) for (const y of [80, 80 + height / 2 - 12, bounds.bottom - 24]) {
      const anchor = {left: x, right: x + 38, top: y, bottom: y + 24};
      for (const contentHeight of [100, 200, 400]) {
        const size = {width: Math.min(360, width), height: Math.min(contentHeight, height)};
        const p = api.mineralSignalBounds(anchor, size, bounds);
        const actualWidth = p.maxWidth ?? size.width;
        assert.ok(p.left >= bounds.left && p.left + actualWidth <= bounds.right);
        assert.ok(p.top >= bounds.top && p.top + size.height <= bounds.bottom);
        assert.ok(p.left + actualWidth <= anchor.left - 8 || p.left >= anchor.right + 8);
      }
    }
  }
});

test("signal capsules preserve count gaps and mining modes without generating table columns", () => {
  const api = app();
  const {panel} = api.renderLocationSignals({en: "Test", signals: [
    {mode: "ship", primaryMaterial: "Copper", clusterKnown: true, clusterCounts: [4, 6], values: [16000, 24000]},
    {mode: "ship", primaryMaterial: "Tin", clusterKnown: true, clusterCounts: [5, 6], values: [21000, 25000]},
    {mode: "fps", shared: true, clusterKnown: true, clusterCounts: [8, 10], values: [3000]},
    {mode: "roc", shared: true, values: [1720]},
  ]}, "Copper", 2);
  assert.equal((panel.match(/class="mineral-signal-entry"/g) || []).length, 4);
  assert.match(panel, /舰采 ·/);
  assert.match(panel, /手采 ·/);
  assert.match(panel, /ROC ·/);
  assert.doesNotMatch(panel, /舰采矿体|手采矿体|ROC 矿体/);
  assert.match(panel, /aria-label="4 块：16,000"/);
  assert.match(panel, /aria-label="6 块：24,000"/);
  assert.doesNotMatch(panel, /矿簇配置|单矿信号|mineral-cluster-counts/);
  assert.doesNotMatch(panel, /<table|<th|<td|[1238] 块|10 块|24,0000|30,000/);
  assert.equal((panel.match(/关闭信号/g) || []).length, 1);
});

test("many cluster configurations remain ordinary capsules in their own reported order", () => {
  const api = app();
  const counts = [2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24];
  const {panel} = api.renderLocationSignals({en: "Many", signals: [{mode: "ship", primaryMaterial: "Copper",
    clusterKnown: true, clusterCounts: counts, values: counts.map(count => count * 4240)}]}, "Copper", 99);
  assert.equal((panel.match(/<span aria-label=/g) || []).length, counts.length);
  assert.doesNotMatch(panel, /矿簇配置|mineral-cluster-counts/);
  assert.match(panel, /aria-label="24 块：101,760"><b>101,760<\/b>/);
  assert.doesNotMatch(panel, /<table|grid-template|colspan|—/);
});

test("every cached mineral location remains in all/system-filtered views without mutating data", () => {
  const api = app();
  const payload = JSON.parse(readFileSync(new URL("../data/mineral-locations.json", import.meta.url), "utf8"));
  api.state.mineralLocations = payload;
  const before = JSON.stringify(payload);
  for (const [name, info] of Object.entries(payload.materials)) {
    const entries = api.mineralLocationEntries(info);
    const all = api.renderMineralLocationGroups(info, name);
    assert.equal((all.match(/data-mineral-location=/g) || []).length, entries.length, name);
    for (const system of api.mineralSystems(info)) {
      const filtered = api.renderMineralLocationGroups(info, name, system.en);
      assert.equal((filtered.match(/data-mineral-location=/g) || []).length,
        entries.filter(({location}) => (location.systemEn || "unknown") === system.en).length, `${name}: ${system.en}`);
    }
  }
  assert.equal(JSON.stringify(payload), before);
});

'use strict';
const { cases, cameras, renderMeta, production, modelStudy } = JSON.parse(document.getElementById('payload').textContent);
const $ = id => document.getElementById(id);
const fallback = value => (value === null || value === undefined || value === '') ? '기록 없음' : String(value);
const number = (v, n = 2) => Number.isFinite(v) ? v.toFixed(n) : '—';
const time = iso => iso ? String(iso).replace('T', ' ').replace(/\.\d+Z$/, 'Z').replace('Z', ' UTC') : '기록 없음';
const clock = iso => iso ? time(iso).split(' ').slice(1).join(' ') : '기록 없음';
const caseNames = { normal: '정상 유량', missing: '측정 누락', stale: '정비 전 기록', partial_blockage: '부분 막힘' };
const camNames = { Overview: '전체 셀', Tooling: '금형', Cooling: '냉각 장치', Operator: '조작반' };
const decisions = { RECOMMEND_RESTART: '재개 권고', REQUEST_CHECK: '재확인 요청', HOLD: '재개 보류' };
const reasons = { TARGET_TEST_WINDOW_IN_BAND: '정비한 회로의 시험 유량이 연속 측정 구간에서 모의 허용 범위를 충족했습니다.', MISSING_TARGET_MEASUREMENT: '정비한 회로의 유량 기록을 찾을 수 없어 재측정이 필요합니다.', NO_POST_MAINTENANCE_TEST: '마지막 유량 측정은 정비 전입니다. 정비 후 순환 시험 기록이 필요합니다.', FLOW_OUTSIDE_SIMULATED_TEST_BAND: '정비한 회로에서 모의 허용 범위를 벗어난 유량이 관측됐습니다.', SENSOR_QUALITY: '유량 센서의 측정 품질을 확인해야 합니다.', FUTURE_OBSERVATION: '판정 시각 이후의 측정값이 포함됐습니다.', INCOMPLETE_OR_EXPIRED_TEST_WINDOW: '요구된 수량과 시각 조건을 충족하는 연속 시험 기록이 부족합니다.', INTERRUPTED_TEST_WINDOW: '시험 측정 간격이 연속 구간 조건을 충족하지 않습니다.', OPEN_MAINTENANCE_ORDER: '정비 완료 시각을 확인해야 합니다.', CHILLER_UNAVAILABLE: '냉각기가 가동 준비 상태에 도달하지 않았습니다.', EVIDENCE_BINDING_OR_UNIT_MISMATCH: '회로 연결 또는 측정 단위 확인이 필요합니다.', HEADER_READY_AND_ORDER_CLOSED: '냉각기 준비 상태와 정비 완료만 반영', HEADER_OR_ORDER: '냉각기 또는 작업지시서 확인 필요' };
const phases = { maintenance: '정비 중', test_setup: '시험 준비', circulation_test: '순환 시험' };
let key = Object.keys(cases)[0], cursor = 0, timer = null, camera = 'Overview';
function node(tag, text, cls) { const n = document.createElement(tag); if (text !== undefined)
    n.textContent = text; if (cls)
    n.className = cls; return n; }
function facts(anchor, data) { anchor.replaceChildren(); for (const [name, value] of data) {
    const row = node('div');
    row.append(node('dt', name), node('dd', fallback(value)));
    anchor.append(row);
} }
function makeOption(v, label) { const o = node('option', label); o.value = v; return o; }
function setCamera(name) { camera = name; $('camera-image').src = cameras[name]; $('camera-image').alt = camNames[name] + ' 카메라의 다이캐스팅 셀 렌더'; $('camera-caption').textContent = camNames[name]; document.querySelectorAll('#cameras button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.cam === name))); }
function submodel(aas, id) { return (aas.submodels || []).find(sm => sm.idShort === id); }
function elem(container, id) { return (container?.submodelElements || container?.value || []).find(p => p.idShort === id); }
function props(container, id) { return elem(container, id)?.value; }
function frameData() { return cases[key].telemetry[cursor]; }
function stop() { clearInterval(timer); timer = null; $('play').textContent = '재생'; $('play').setAttribute('aria-label', '계측 기록 재생'); }
function chooseCase(id) {
    stop();
    key = id;
    const d = cases[key], rev = d.review, ev = d.evidence;
    cursor = d.telemetry.length - 1;
    $('frame').max = String(cursor);
    $('frame').value = String(cursor);
    const action = rev.decision.action, reason = rev.decision.reason;
    $('action').textContent = decisions[action] || action;
    $('action-icon').textContent = action === 'RECOMMEND_RESTART' ? '✓' : action === 'HOLD' ? 'Ⅱ' : '?';
    $('decision-panel').className = 'decision panel ' + (action === 'HOLD' ? 'hold' : action === 'REQUEST_CHECK' ? 'check' : '');
    $('decision-asof').textContent = clock(rev.evaluated_at);
    $('reason').textContent = reasons[reason] || reason;
    const ids = rev.decision.evidence_ids || [];
    facts($('decision-facts'), [['정비 대상', rev.target_circuit], ['정비 완료', clock(ev.maintenance?.completed_at)], ['근거 기록', ids.length ? ids.join(' · ') : '참조할 기록 없음'], ['최종 승인', rev.decision.final_authority === 'operator' ? '작업자' : rev.decision.final_authority]]);
    $('baseline').textContent = (decisions[rev.baseline.action] || rev.baseline.action) + ' · ' + (reasons[rev.baseline.reason] || rev.baseline.reason);
    $('transport').textContent = rev.transport || '';
    const trace = $('trace');
    trace.replaceChildren();
    for (const item of rev.trace) {
        const details = node('details'), head = node('summary');
        head.append(node('span', String(item.step).padStart(2, '0'), 'step'), node('span', item.tool, 'tool'));
        details.append(head, node('pre', JSON.stringify({ arguments: item.arguments, result: item.result }, null, 2)));
        trace.append(details);
    }
    const used = $('used-records');
    used.replaceChildren();
    const records = (ev.observations || []).filter(r => ids.includes(r.id));
    for (const record of records) {
        const line = node('p');
        line.append(node('b', record.id), document.createTextNode(` · ${clock(record.observed_at)} · ${number(record.flow_lpm)} L/min · ${phases[record.context] || ({ pre_maintenance_test: '정비 전 측정' }[record.context]) || record.context}`));
        used.append(line);
    }
    if (!records.length)
        used.append(node('p', '이번 권고에서 인용한 관측 기록이 없습니다.'));
    const policy = elem(submodel(d.aas, 'ManufacturingProcess'), 'ReviewPolicy'), band = [props(policy, 'LowerFlow'), props(policy, 'UpperFlow')];
    const context = elem(submodel(d.aas, 'Maintenance'), 'BenchmarkContext');
    const rows = [['작업지시서', ev.maintenance?.work_order], ['평가 시각', time(rev.evaluated_at)], ['시뮬레이션 소스', rev.evidence_source || ev.source], ['A2M 클라이언트', rev.a2m_client], ['평가 정책', rev.policy], ['생산 명령 전송', rev.decision.production_command_sent === false ? '없음' : fallback(rev.decision.production_command_sent)]];
    if (Number.isFinite(ev.physics_steps))
        rows.splice(3, 0, ['물리 스텝 수', ev.physics_steps.toLocaleString('ko-KR')]);
    if (context)
        rows.push(['정비 과제 출처', `AssetOpsBench #${props(context, 'ScenarioId')} · ${props(context, 'Chiller')} 작업지시 묶음`]);
    facts($('provenance'), rows);
    const shellTree = $('aas-tree');
    shellTree.replaceChildren();
    for (const shell of d.aas.assetAdministrationShells || []) {
        const line = node('p'), title = node('b', shell.idShort);
        line.append(title);
        const names = (shell.submodels || []).flatMap(ref => (ref.keys || []).map(k => (d.aas.submodels || []).find(sm => sm.id === k.value)?.idShort).filter(Boolean));
        line.append(document.createTextNode(' — ' + names.join(' · ')));
        shellTree.append(line);
    }
    $('signal-note').textContent = band.every(v => v !== undefined) ? `모의 판정 기준 ${band[0]}–${band[1]} L/min · 연속 ${props(policy, 'RequiredConsecutiveSamples')}개 기록. 센서 상태가 유효한 구간만 곡선으로 표시합니다.` : '센서 상태가 유효한 구간만 곡선으로 표시합니다.';
    chooseFrame(cursor);
    showRaw();
}
function showRaw() { const type = $('raw-choice').value; $('raw').textContent = JSON.stringify(cases[key][type], null, 2); }
function chooseFrame(n) {
    cursor = Math.max(0, Math.min(cases[key].telemetry.length - 1, Math.round(+n)));
    $('frame').value = cursor;
    const f = frameData();
    $('frame-time').textContent = number(f.time_s, 1) + ' s';
    $('phase').textContent = phases[f.phase] || f.phase || '기록 없음';
    const cards = $('circuits');
    cards.replaceChildren();
    const target = cases[key].review.target_circuit;
    for (const [id, sensor] of Object.entries(f.circuits)) {
        const clean = sensor.sensor_valid === true;
        const b = node('div', undefined, 'reading' + (id === target ? ' target' : ''));
        const name = node('span', id, 'branch');
        b.append(name);
        if (id === target)
            b.append(node('span', '정비 대상', 'target-tag'));
        const value = node('div', number(sensor.flow_lpm), 'value');
        value.append(node('small', 'L/min'));
        b.append(value);
        const quality = clean ? '유효 신호' : sensor.observed_at ? '이전 기록 · 갱신 중단' : '신호 누락';
        b.append(node('div', quality, 'quality'));
        const metrics = node('dl');
        facts(metrics, [['입구 / 출구', `${number(sensor.inlet_c, 1)} / ${number(sensor.outlet_c, 1)} °C`], ['마지막 관측', clock(sensor.observed_at)]]);
        b.append(metrics);
        cards.append(b);
    }
    drawChart();
}
const svgNS = 'http://www.w3.org/2000/svg';
function elSvg(tag, attrs, txt) { const n = document.createElementNS(svgNS, tag); for (const [k, v] of Object.entries(attrs))
    n.setAttribute(k, v); if (txt !== undefined)
    n.textContent = txt; return n; }
function drawChart() {
    const d = cases[key], frames = d.telemetry;
    const W = Math.max(295, Math.round($('chart').getBoundingClientRect().width) || 600), H = 161;
    const [L, R, T, B] = [33, 12, 12, 23];
    const x0 = frames[0].time_s, x1 = frames.at(-1).time_s;
    const policy = elem(submodel(d.aas, 'ManufacturingProcess'), 'ReviewPolicy');
    const low = Number(props(policy, 'LowerFlow')), high = Number(props(policy, 'UpperFlow'));
    const visible = frames.flatMap(f => Object.values(f.circuits)).filter(q => q.sensor_valid && Number.isFinite(q.flow_lpm)).map(q => q.flow_lpm);
    const ymax = Math.ceil(Math.max(1, Number.isFinite(high) ? high : 0, ...visible) * 2) / 2;
    const x = t => L + (t - x0) / Math.max(.001, x1 - x0) * (W - L - R);
    const y = v => H - B - v / ymax * (H - B - T);
    const svg = elSvg('svg', { viewBox: `0 0 ${W} ${H}`, 'aria-hidden': 'true' });
    const label = (tx, ty, msg, anchor = 'start') => elSvg('text', { x: tx, y: ty, fill: '#9bb0b1', 'text-anchor': anchor, 'font-size': 10, 'font-family': 'Consolas,monospace' }, msg);
    if (Number.isFinite(low) && Number.isFinite(high))
        svg.append(elSvg('rect', { x: L, y: y(high), width: W - L - R, height: y(low) - y(high), fill: '#304f46', opacity: .45 }));
    for (const v of [0, ymax / 2, ymax]) {
        svg.append(elSvg('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: '#405053', 'stroke-dasharray': '2 5' }), label(L - 6, y(v) + 3, String(+v.toFixed(2)), 'end'));
    }
    for (let i = 0; i <= 4; i++) {
        const t = x0 + (x1 - x0) * i / 4;
        svg.append(label(x(t), H - 4, String(+t.toFixed(1)) + (i === 4 ? ' s' : ''), i === 4 ? 'end' : 'middle'));
    }
    const colors = ['#77aaff', '#87d9c1'];
    const ids = Object.keys(frames[0].circuits);
    const legend = $('legend');
    legend.replaceChildren();
    ids.forEach((id, index) => {
        let line = '', pen = false;
        const q = frames.slice(0, cursor + 1);
        for (const f of q) {
            const sensor = f.circuits[id];
            if (!sensor?.sensor_valid || !Number.isFinite(sensor.flow_lpm)) {
                pen = false;
                continue;
            }
            line += `${pen ? 'L' : 'M'}${x(f.time_s).toFixed(2)} ${y(sensor.flow_lpm).toFixed(2)} `;
            pen = true;
        }
        svg.append(elSvg('path', { d: line, fill: 'none', stroke: colors[index % 2], 'stroke-width': index === 0 ? 3.6 : 2.3, 'stroke-linejoin': 'round', 'stroke-dasharray': index === 0 ? 'none' : '6 3' }));
        const e = node('span');
        e.append(node('i'), document.createTextNode(id));
        legend.append(e);
    });
    const cx = x(frameData().time_s);
    svg.append(elSvg('line', { x1: cx, x2: cx, y1: T, y2: H - B, stroke: '#dfede7', 'stroke-dasharray': '2 3' }));
    $('chart').replaceChildren(svg);
}
Object.keys(cases).forEach(k => $('case').append(makeOption(k, caseNames[k] || k)));
$('case').addEventListener('change', e => chooseCase(e.target.value));
Object.keys(cameras).forEach(k => { const b = node('button', camNames[k] || k); b.type = 'button'; b.dataset.cam = k; b.addEventListener('click', () => setCamera(k)); $('cameras').append(b); });
if (renderMeta?.renderer)
    $('renderer').textContent = String(renderMeta.renderer);
$('frame').addEventListener('input', e => { stop(); chooseFrame(e.target.value); });
$('raw-choice').addEventListener('change', showRaw);
$('play').addEventListener('click', () => { if (timer) {
    stop();
    return;
} if (cursor === cases[key].telemetry.length - 1)
    chooseFrame(0); $('play').textContent = '정지'; $('play').setAttribute('aria-label', '계측 기록 정지'); timer = setInterval(() => { if (cursor >= cases[key].telemetry.length - 1) {
    stop();
    return;
} chooseFrame(cursor + 1); }, Math.max(50, Math.min(600, ((cases[key].telemetry[1]?.time_s ?? .2) - cases[key].telemetry[0].time_s) * 1000))); });
setCamera(camera);
chooseCase(key);
let resizeFrame;
window.addEventListener('resize', () => { cancelAnimationFrame(resizeFrame); resizeFrame = requestAnimationFrame(drawChart); });

const prodPhase = { close_guard: '가드 닫힘', clamp: '형체', meter_charge: '용탕 정량 공급', slow_shot: '저속 사출', fast_shot: '고속 사출', hold_pressure: '보압·응고', release_pressure: '압력 해제', open_die: '형개', eject: '이젝터 전진', catch: '주물 낙하·수취', retract_ejector: '이젝터 복귀', complete: '사이클 완료' };
const metrics = [
    [6, '캐비티 충전율', '%', 1], [4, '금속 응고율', '%', 1], [7, '캐비티 압력', 'MPa', 2],
    [3, '금속 온도', '°C', 1], [12, '금형 온도', '°C', 1], [11, '냉각수 출구 온도', '°C', 1],
    [2, '용탕 공급 유량', 'L/s', 3], [5, '형판 간격', 'mm', 1], [8, '이젝터 변위', 'mm', 1],
    [9, '주물 높이', 'm', 3], [10, '받이 접촉 횟수', '회', 0]
];
let cycleIndex = 0, mode = 'review';
const metricDef = () => metrics.find(m => m[0] === Number($('metric').value)) || metrics[0];
function selectMode(next) {
    if (next === 'production' && !production)
        return;
    mode = next;
    const isCycle = mode === 'production';
    $('production-view').hidden = !isCycle;
    $('review-view').hidden = isCycle;
    $('review-select').hidden = isCycle;
    $('production-tab').setAttribute('aria-pressed', String(isCycle));
    $('review-tab').setAttribute('aria-pressed', String(!isCycle));
    stop();
    if (isCycle)
        drawProcess(cycleIndex);
    else {
        $('cycle-film').pause();
        drawChart();
    }
}
function drawProcess(index) {
    if (!production || mode !== 'production')
        return;
    const rows = production.series;
    cycleIndex = Math.max(0, Math.min(rows.length - 1, index));
    const row = rows[cycleIndex];
    $('process-frame').value = String(cycleIndex);
    $('cycle-phase').textContent = prodPhase[row[1]] || row[1];
    $('cycle-time').textContent = number(row[0], 2) + ' s';
    $('process-clock').textContent = number(row[0], 2) + ' s';
    facts($('cycle-facts'), [['형판 간격', number(row[5], 1) + ' mm'], ['용탕 공급 유량', number(row[2], 3) + ' L/s'], ['금속 온도', number(row[3], 1) + ' °C'], ['금형 온도', number(row[12], 1) + ' °C'], ['충전율 / 응고율', number(row[6], 1) + '% / ' + number(row[4], 1) + '%'], ['캐비티 압력', number(row[7], 2) + ' MPa'], ['받이 접촉', row[10] + '회']]);
    const [col, name, unit, digits] = metricDef();
    $('metric-axis').textContent = name + ' · ' + unit;
    const values = rows.map(r => r[col]).filter(Number.isFinite);
    const min = values.length ? Math.min(0, ...values) : 0;
    const max = values.length ? Math.max(min + 0.01, ...values) : 1;
    const range = max - min;
    const W = Math.max(280, Math.round($('process-chart').getBoundingClientRect().width) || 700), H = 176, L = 47, R = 14, T = 16, B = 22;
    const end = rows.at(-1)[0];
    const x = t => L + (W - L - R) * t / end;
    const y = v => H - B - (H - B - T) * (v - min) / range;
    const svg = elSvg('svg', { viewBox: `0 0 ${W} ${H}`, 'aria-hidden': 'true' });
    const label = (xx, yy, txt, anchor = 'start') => elSvg('text', { x: xx, y: yy, fill: '#a4b7b7', 'font-size': 10, 'font-family': 'Consolas,monospace', 'text-anchor': anchor }, txt);
    for (const v of [min, min + range / 2, max])
        svg.append(elSvg('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: '#405053', 'stroke-dasharray': '2 5' }), label(L - 5, y(v) + 3, number(v, digits), 'end'));
    for (let j = 0; j <= 4; j++) {
        const t = j * end / 4;
        svg.append(label(x(t), H - 4, number(t, 1) + (j === 4 ? ' s' : ''), j === 4 ? 'end' : 'middle'));
    }
    let path = '', pen = false;
    for (const r of rows) {
        if (!Number.isFinite(r[col])) {
            pen = false;
            continue;
        }
        path += `${pen ? 'L' : 'M'}${x(r[0]).toFixed(1)} ${y(r[col]).toFixed(1)} `;
        pen = true;
    }
    svg.append(elSvg('path', { d: path, stroke: '#87d9c1', fill: 'none', 'stroke-width': 2 }));
    svg.append(elSvg('line', { x1: x(row[0]), x2: x(row[0]), y1: T, y2: H - B, stroke: '#e9bd79', 'stroke-dasharray': '3 2' }));
    if (Number.isFinite(row[col]))
        svg.append(elSvg('circle', { cx: x(row[0]), cy: y(row[col]), r: 3.2, fill: '#e9bd79' }));
    $('process-chart').replaceChildren(svg);
}
function frameAtRow(index) {
    const a = production.film.rows;
    let lo = 0, hi = a.length - 1;
    while (lo < hi) {
        const mid = Math.floor((lo + hi) / 2);
        if (a[mid] < index)
            lo = mid + 1;
        else
            hi = mid;
    }
    return lo;
}
if (modelStudy?.raw_model) {
    const a = modelStudy.raw_model, g = modelStudy.recovery_with_guard, n = $('study-note');
    n.hidden = false;
    n.textContent = `별도 언어모델 실험에서 원래 모델의 기준 일치는 ${a.reference_matches}/${a.cases}건, 정비 회로 조회는 ${modelStudy.target_read_count}/${a.cases}건이었습니다.` + (g ? ` AAS로 대상 회로를 복구하고 검증한 뒤의 최종 권고는 ${g.reference_matches}/${g.cases}건 일치했습니다.` : '');
}
$('review-tab').addEventListener('click', () => selectMode('review'));
$('production-tab').addEventListener('click', () => selectMode('production'));
if (production) {
    const check = production.check, video = $('cycle-film');
    const metricsSelect = $('metric');
    for (const [id, name] of metrics)
        metricsSelect.append(makeOption(id, name));
    metricsSelect.addEventListener('change', () => drawProcess(cycleIndex));
    $('process-frame').max = String(production.series.length - 1);
    let ignoreSeek = false;
    $('process-frame').addEventListener('input', e => {
        const i = Number(e.target.value);
        video.pause();
        if (production.film) {
            ignoreSeek = true;
            video.currentTime = frameAtRow(i) / production.film.fps;
        }
        drawProcess(i);
    });
    if (production.video) {
        video.src = production.video;
        video.poster = cameras.Overview;
        $('video-note').textContent = '구간마다 재생 속도가 다릅니다. 아래 수치는 영상 프레임에 대응하는 시뮬레이션 기록입니다.';
        const sync = () => {
            if (ignoreSeek)
                return;
            const idx = Math.min(production.film.rows.length - 1, Math.max(0, Math.floor(video.currentTime * production.film.fps)));
            drawProcess(production.film.rows[idx]);
        };
        video.addEventListener('timeupdate', sync);
        video.addEventListener('seeked', () => {
            if (ignoreSeek) {
                ignoreSeek = false;
                return;
            }
            sync();
        });
    }
    else {
        video.hidden = true;
        $('video-note').textContent = '이 파일에는 렌더링 영상이 포함되지 않았습니다. 시계열에서 계산 결과를 확인할 수 있습니다.';
    }
    facts($('physics-check'), [['계산 주기 / 기록', `${check.physics_hz} Hz · ${check.logged_steps.toLocaleString('ko-KR')} 스텝`], ['용탕 투입 질량', number(check.charge_kg, 3) + ' kg'], ['최고 캐비티 압력', number(check.peak_cavity_pressure_mpa, 2) + ' MPa'], ['최초 받이 접촉', number(check.first_catcher_contact_s, 3) + ' s'], ['분리 후 낙하 거리', number(check.fall_to_contact_m, 3) + ' m'], ['낙하 가속도 중앙값', number(check.free_fall_med_accel_m_s2, 2) + ' m/s²'], ['받이 안착', check.settled_on_catcher ? '확인' : '미확인']]);
    $('physics-source').textContent = `정비 승인 조건 ${check.authorization?.case || '기록 없음'} · 냉각 회로 유량 ${number(check.authorization?.flow_lpm, 2)} L/min. 변위와 접촉은 시뮬레이터 기록이며 열·압력·충전율은 공정 모델 계산값입니다.`;
    selectMode('production');
}
else {
    $('production-tab').hidden = true;
    selectMode('review');
}
window.addEventListener('resize', () => {
    if (mode === 'production')
        requestAnimationFrame(() => drawProcess(cycleIndex));
});
function showFastFill(index) {
    if (!production?.flow || mode !== 'production')
        return;
    const data = production.flow.series;
    const i = Math.max(0, Math.min(data.length - 1, Number(index)));
    const [begin, end] = [data[0][0], data.at(-1)[0]];
    const ymax = Math.ceil(Math.max(...data.map(r => Math.max(r[1], r[2]))) / 5) * 5;
    const width = Math.max(280, $('fast-chart').clientWidth || 700), height = 145;
    const x = t => 40 + (width - 58) * (t - begin) / (end - begin);
    const y = volume => height - 24 - (height - 36) * volume / ymax;
    const svg = elSvg('svg', { viewBox: `0 0 ${width} ${height}`, 'aria-hidden': 'true' });
    const text = (xx, yy, s, anchor) => elSvg('text', { x: xx, y: yy, fill: '#a4b7b7', 'text-anchor': anchor, 'font-family': 'Consolas,monospace', 'font-size': 10 }, s);
    for (const v of [0, ymax / 2, ymax]) {
        svg.append(elSvg('line', { x1: 40, x2: width - 18, y1: y(v), y2: y(v), stroke: '#405053', 'stroke-dasharray': '2 5' }), text(34, y(v) + 3, String(v), 'end'));
    }
    for (let k = 0; k <= 4; k++) {
        const t = begin + k * (end - begin) / 4;
        svg.append(text(x(t), height - 5, number(t, 3) + (k === 4 ? ' s' : ''), k === 4 ? 'end' : 'middle'));
    }
    for (const column of [1, 2]) {
        const path = data.map((row, j) => (j ? 'L' : 'M') + x(row[0]).toFixed(2) + ' ' + y(row[column]).toFixed(2)).join(' ');
        svg.append(elSvg('path', { d: path, fill: 'none', stroke: column === 1 ? '#77aaff' : '#87d9c1', 'stroke-width': column === 1 ? 3.7 : 2.0, 'stroke-dasharray': column === 1 ? 'none' : '5 3' }));
    }
    const current = data[i];
    svg.append(elSvg('line', { x1: x(current[0]), x2: x(current[0]), y1: 10, y2: height - 24, stroke: '#e9bd79' }));
    $('fast-chart').replaceChildren(svg);
    $('fast-frame').value = String(i);
    $('fast-clock').textContent = number(current[0], 4) + ' s';
    $('fast-value').textContent = `누적 금속 체적 · 좌측 ${number(current[1], 2)} cm³ / 우측 ${number(current[2], 2)} cm³`;
}
if (production?.flow) {
    $('fast-fill').hidden = false;
    $('fast-frame').max = String(production.flow.series.length - 1);
    $('fast-res').textContent = `제어체적 ${production.flow.cells.toLocaleString('ko-KR')}개 · 표시점 ${production.flow.samples.toLocaleString('ko-KR')}개`;
    const alternate = production.flow.gateComparison;
    if (alternate) {
        const report = document.createElement('p');
        report.className = 'signal-note';
        report.textContent = `게이트 변경 실험 · 우측 통과 면적을 기준의 ${number(100 * alternate.areaRatio, 0)}%로 줄였을 때, ${number(alternate.time, 4)}초의 충전량은 좌측 ${number(alternate.volumes[0], 2)} cm³, 우측 ${number(alternate.volumes[1], 2)} cm³였습니다.`;
        $('fast-fill').append(report);
    }
    $('fast-frame').addEventListener('input', e => showFastFill(e.target.value));
    $('production-tab').addEventListener('click', () => showFastFill($('fast-frame').value));
    window.addEventListener('resize', () => requestAnimationFrame(() => showFastFill($('fast-frame').value)));
    showFastFill(Math.floor(production.flow.series.length / 2));
}

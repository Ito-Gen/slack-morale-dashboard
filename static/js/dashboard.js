const API_BASE = '/api/v1';
let currentDays = 30;
let trendsChart = null;
let channelsChart = null;
let topicsChart = null;
let memberHistoryChart = null;

// Chart.jsグローバル設定
Chart.defaults.color = '#94a3b8';
Chart.defaults.borderColor = '#334155';
Chart.defaults.font.family = "'Segoe UI', 'Hiragino Sans', 'Meiryo', sans-serif";

// 初期化
document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('daysSelect').addEventListener('change', (e) => {
        currentDays = parseInt(e.target.value);
        refreshAll();
    });
    refreshAll();
    // 5分ごとに自動更新
    setInterval(refreshAll, 5 * 60 * 1000);
});

async function fetchJSON(endpoint) {
    try {
        const resp = await fetch(`${API_BASE}${endpoint}`);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        return await resp.json();
    } catch (e) {
        console.error(`Failed to fetch ${endpoint}:`, e);
        return null;
    }
}

async function refreshAll() {
    document.getElementById('lastUpdated').textContent =
        '更新: ' + new Date().toLocaleTimeString('ja-JP');

    await Promise.all([
        loadOverview(),
        loadTrends(),
        loadChannels(),
        loadTopics(),
        loadMembers(),
        loadAlerts(),
    ]);
    loadAdminStatus();
}

// --- Overview KPIカード ---
async function loadOverview() {
    const data = await fetchJSON(`/overview?days=${currentDays}`);
    if (!data) return;

    const sentEl = document.getElementById('kpiSentiment');
    const motEl = document.getElementById('kpiMotivation');
    const msgEl = document.getElementById('kpiMessages');
    const memEl = document.getElementById('kpiMembers');
    const trendEl = document.getElementById('kpiSentimentTrend');

    sentEl.textContent = data.current_avg_sentiment != null
        ? data.current_avg_sentiment.toFixed(2) : '-';
    motEl.textContent = data.current_avg_motivation != null
        ? data.current_avg_motivation.toFixed(2) : '-';
    msgEl.textContent = data.total_messages_analyzed.toLocaleString();
    memEl.textContent = `${data.active_members} メンバー`;
    // アラート数は loadAlerts で設定

    const trendMap = {
        improving: { text: '良くなっている', cls: 'trend-improving', icon: '↑' },
        declining: { text: '下がっている', cls: 'trend-declining', icon: '↓' },
        stable:    { text: '横ばい', cls: 'trend-stable', icon: '→' },
    };
    const t = trendMap[data.sentiment_trend] || trendMap.stable;
    trendEl.textContent = `${t.icon} ${t.text}`;
    trendEl.className = `kpi-trend ${t.cls}`;
}

// --- トレンドチャート ---
async function loadTrends() {
    const data = await fetchJSON(`/trends?days=${currentDays}`);
    if (!data) return;

    const ctx = document.getElementById('trendsChart').getContext('2d');

    if (trendsChart) trendsChart.destroy();

    trendsChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: data.labels.map(formatDate),
            datasets: [
                {
                    label: '感情（気分）',
                    data: data.sentiment,
                    borderColor: '#3b82f6',
                    backgroundColor: 'rgba(59, 130, 246, 0.1)',
                    fill: true,
                    tension: 0.3,
                    pointRadius: 2,
                    pointHoverRadius: 5,
                },
                {
                    label: 'やる気（意欲）',
                    data: data.motivation,
                    borderColor: '#10b981',
                    backgroundColor: 'rgba(16, 185, 129, 0.1)',
                    fill: true,
                    tension: 0.3,
                    pointRadius: 2,
                    pointHoverRadius: 5,
                },
            ],
        },
        options: {
            responsive: true,
            interaction: { mode: 'index', intersect: false },
            scales: {
                y: {
                    min: -1,
                    max: 1,
                    grid: { color: '#1e293b' },
                },
                x: {
                    grid: { display: false },
                },
            },
            plugins: {
                legend: { position: 'top' },
                tooltip: {
                    callbacks: {
                        afterBody: (items) => {
                            const idx = items[0].dataIndex;
                            return `メッセージ数: ${data.message_counts[idx]}`;
                        },
                    },
                },
            },
        },
    });
}

// --- チャンネル比較 ---
async function loadChannels() {
    const data = await fetchJSON(`/channels?days=${currentDays}`);
    if (!data || data.length === 0) return;

    const ctx = document.getElementById('channelsChart').getContext('2d');
    if (channelsChart) channelsChart.destroy();

    const labels = data.map(c => c.name);
    const sentiments = data.map(c => c.avg_sentiment || 0);
    const colors = sentiments.map(s => scoreColor(s));

    channelsChart = new Chart(ctx, {
        type: 'bar',
        data: {
            labels,
            datasets: [{
                label: '感情（気分）',
                data: sentiments,
                backgroundColor: colors,
                borderRadius: 4,
            }],
        },
        options: {
            responsive: true,
            indexAxis: 'y',
            scales: {
                x: { min: -1, max: 1, grid: { color: '#1e293b' } },
                y: { grid: { display: false } },
            },
            plugins: { legend: { display: false } },
        },
    });
}

// --- トピック ---
async function loadTopics() {
    const data = await fetchJSON(`/topics?days=${currentDays}&limit=8`);
    if (!data || data.length === 0) return;

    const ctx = document.getElementById('topicsChart').getContext('2d');
    if (topicsChart) topicsChart.destroy();

    const labels = data.map(t => t.topic);
    const counts = data.map(t => t.count);
    const colors = data.map(t => scoreColor(t.avg_sentiment || 0));

    topicsChart = new Chart(ctx, {
        type: 'bar',
        data: {
            labels,
            datasets: [{
                label: '出現回数',
                data: counts,
                backgroundColor: colors,
                borderRadius: 4,
            }],
        },
        options: {
            responsive: true,
            indexAxis: 'y',
            scales: {
                x: { grid: { color: '#1e293b' } },
                y: { grid: { display: false } },
            },
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        afterLabel: (item) => {
                            return `感情: ${data[item.dataIndex].avg_sentiment?.toFixed(2) || '-'}`;
                        },
                    },
                },
            },
        },
    });
}

// 要注意詳細用（メンバーデータを保持）
let _membersConcernData = {};

// --- メンバーテーブル ---
async function loadMembers() {
    const data = await fetchJSON(`/members?days=${currentDays}`);
    if (!data) return;

    _membersConcernData = {};
    const tbody = document.getElementById('membersBody');
    tbody.innerHTML = '';

    data.forEach(member => {
        if (member.concern_flag && member.concern_details?.length) {
            _membersConcernData[member.slack_user_id] = {
                display_name: member.display_name,
                concern_details: member.concern_details,
            };
        }
        const tr = document.createElement('tr');
        tr.onclick = () => showMemberHistory(member.slack_user_id, member.display_name);

        const sentScore = member.avg_sentiment != null ? member.avg_sentiment.toFixed(2) : '-';
        const motScore = member.avg_motivation != null ? member.avg_motivation.toFixed(2) : '-';
        const sentWidth = member.avg_sentiment != null ? Math.abs(member.avg_sentiment) * 100 : 0;
        const motWidth = member.avg_motivation != null ? member.avg_motivation * 100 : 0;

        const trendMap = {
            improving: { icon: '↑', text: '良くなっている', cls: 'trend-improving' },
            declining: { icon: '↓', text: '下がっている', cls: 'trend-declining' },
            stable:    { icon: '→', text: '横ばい', cls: 'trend-stable' },
        };
        const t = trendMap[member.trend] || trendMap.stable;

        const concern = member.concern_flag
            ? ' <span class="concern-badge" onclick="event.stopPropagation(); showConcernDetails(\'' + String(member.slack_user_id).replace(/'/g, "\\'") + '\')">要注意</span>'
            : '';

        tr.innerHTML = `
            <td>
                <div class="member-name">
                    ${member.avatar_url
                        ? `<img class="member-avatar" src="${escapeHtml(member.avatar_url)}" alt="">`
                        : '<div class="member-avatar"></div>'}
                    <span>${escapeHtml(member.display_name)}${concern}</span>
                </div>
            </td>
            <td>
                <div class="score-bar">
                    <div class="score-bar-fill" style="width:${sentWidth}px;background:${scoreColor(member.avg_sentiment || 0)}"></div>
                    <span>${sentScore}</span>
                </div>
            </td>
            <td>
                <div class="score-bar">
                    <div class="score-bar-fill" style="width:${motWidth}px;background:${scoreColor(member.avg_motivation != null ? member.avg_motivation * 2 - 1 : 0)}"></div>
                    <span>${motScore}</span>
                </div>
            </td>
            <td>${member.message_count}</td>
            <td><span class="${t.cls}">${t.icon} ${t.text}</span></td>
        `;
        tbody.appendChild(tr);
    });
}

// --- メンバー詳細モーダル ---
async function showMemberHistory(userId, displayName) {
    const data = await fetchJSON(`/members/${userId}/history?days=${currentDays}`);
    if (!data) return;

    document.getElementById('modalMemberName').textContent = data.display_name;
    document.getElementById('memberModal').style.display = 'flex';

    const ctx = document.getElementById('memberHistoryChart').getContext('2d');
    if (memberHistoryChart) memberHistoryChart.destroy();

    memberHistoryChart = new Chart(ctx, {
        type: 'line',
        data: {
            labels: data.labels.map(formatDate),
            datasets: [
                {
                    label: '感情（気分）',
                    data: data.sentiment,
                    borderColor: '#3b82f6',
                    backgroundColor: 'rgba(59, 130, 246, 0.1)',
                    fill: true,
                    tension: 0.3,
                },
                {
                    label: 'やる気（意欲）',
                    data: data.motivation,
                    borderColor: '#10b981',
                    backgroundColor: 'rgba(16, 185, 129, 0.1)',
                    fill: true,
                    tension: 0.3,
                },
            ],
        },
        options: {
            responsive: true,
            scales: {
                y: { min: -1, max: 1, grid: { color: '#1e293b' } },
                x: { grid: { display: false } },
            },
        },
    });
}

function closeMemberModal() {
    document.getElementById('memberModal').style.display = 'none';
}

function showConcernDetails(slackUserId) {
    const data = _membersConcernData[slackUserId];
    if (!data || !data.concern_details?.length) return;

    document.getElementById('concernModalTitle').textContent =
        data.display_name + ' さん - 要注意の理由';
    const listEl = document.getElementById('concernModalList');
    listEl.innerHTML = '';

    data.concern_details.forEach((item) => {
        const div = document.createElement('div');
        div.className = 'concern-item';
        const reason = item.concern_reason || '（理由は分析結果に含まれていません）';
        const msg = item.message_text || '（メッセージなし）';
        const dateStr = item.message_date ? new Date(item.message_date).toLocaleDateString('ja-JP') : '';
        div.innerHTML = `
            <div class="concern-item-date">${escapeHtml(dateStr)}</div>
            <div class="concern-item-reason">理由: ${escapeHtml(reason)}</div>
            <div class="concern-item-message">「${escapeHtml(msg)}」</div>
        `;
        listEl.appendChild(div);
    });

    document.getElementById('concernModal').style.display = 'flex';
}

function closeConcernModal() {
    document.getElementById('concernModal').style.display = 'none';
}

// Escキーでモーダルを閉じる
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        closeMemberModal();
        closeConcernModal();
    }
});

// --- アラート ---
async function loadAlerts() {
    const data = await fetchJSON(`/alerts?days=7`);
    document.getElementById('kpiAlerts').textContent = (data && data.length) ? data.length : 0;

    if (!data || data.length === 0) {
        document.getElementById('alertsSection').style.display = 'none';
        document.getElementById('kpiAlertSeverity').textContent = 'なし';
        return;
    }

    document.getElementById('alertsSection').style.display = 'block';
    const list = document.getElementById('alertsList');
    list.innerHTML = '';

    const criticalCount = data.filter(a => a.severity === 'critical').length;
    const warningCount = data.filter(a => a.severity === 'warning').length;

    const parts = [];
    if (criticalCount > 0) parts.push(`${criticalCount} 重大`);
    if (warningCount > 0) parts.push(`${warningCount} 警告`);
    document.getElementById('kpiAlertSeverity').textContent = parts.join(' / ') || 'なし';

    data.forEach(alert => {
        const div = document.createElement('div');
        div.className = `alert-item alert-${alert.severity}`;
        const icon = alert.severity === 'critical' ? '🔴' : '🟡';
        div.innerHTML = `
            <span class="alert-icon">${icon}</span>
            <div class="alert-content">
                <div class="alert-subject">${escapeHtml(alert.subject)}</div>
                <div class="alert-message">${escapeHtml(alert.message)}</div>
            </div>
        `;
        list.appendChild(div);
    });
}

// --- ユーティリティ ---
function scoreColor(score) {
    if (score > 0.3) return '#34d399';
    if (score > 0) return '#86efac';
    if (score > -0.3) return '#fbbf24';
    return '#f87171';
}

function formatDate(isoDate) {
    const d = new Date(isoDate);
    return `${d.getMonth() + 1}/${d.getDate()}`;
}

function escapeHtml(str) {
    if (!str) return '';
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

// --- 管理操作 ---
async function _handleAdminResponse(resp, successMsg) {
    let text;
    try {
        text = await resp.text();
    } catch (e) {
        return 'レスポンスの取得に失敗しました';
    }
    if (!resp.ok) {
        try {
            const err = JSON.parse(text);
            const detail = err.detail;
            const msg = Array.isArray(detail) ? detail[0] : (detail || err.message);
            return msg || `HTTP ${resp.status}: ${text.slice(0, 100)}`;
        } catch {
            return `HTTP ${resp.status}: ${text.slice(0, 80)}...`;
        }
    }
    try {
        const data = JSON.parse(text);
        return data.message || successMsg;
    } catch {
        return successMsg;
    }
}

async function triggerFetch() {
    const btn = document.getElementById('triggerFetchBtn');
    btn.disabled = true;
    document.getElementById('adminStatus').textContent = 'Slack取得を開始中...';
    try {
        const resp = await fetch(`${API_BASE}/admin/trigger-fetch`, { method: 'POST' });
        const msg = await _handleAdminResponse(resp, '開始しました');
        document.getElementById('adminStatus').textContent = msg;
        if (resp.ok) setTimeout(refreshAll, 2000);
    } catch (e) {
        document.getElementById('adminStatus').textContent = 'エラー: ' + e.message;
    }
    btn.disabled = false;
}

async function triggerAnalysis() {
    const btn = document.getElementById('triggerAnalysisBtn');
    btn.disabled = true;
    document.getElementById('adminStatus').textContent = 'LLM分析を開始中...';
    try {
        const resp = await fetch(`${API_BASE}/admin/trigger-analysis`, { method: 'POST' });
        const msg = await _handleAdminResponse(resp, '開始しました');
        document.getElementById('adminStatus').textContent = msg;
        if (resp.ok) {
            _pollUntilAnalysisComplete();
        }
    } catch (e) {
        document.getElementById('adminStatus').textContent = 'エラー: ' + e.message;
    }
    btn.disabled = false;
}

async function _pollUntilAnalysisComplete() {
    for (let i = 0; i < 60; i++) {
        await new Promise(r => setTimeout(r, 5000));
        const data = await fetchJSON('/admin/status');
        if (!data) continue;
        const parts = [];
        if (data.last_fetch_result) parts.push(data.last_fetch_result);
        if (data.last_analysis_result) parts.push(data.last_analysis_result);
        parts.push(`メッセージ: ${data.total_messages} (未分析: ${data.unanalyzed_messages})`);
        document.getElementById('adminStatus').textContent = parts.join(' | ');
        if (data.unanalyzed_messages === 0 && data.total_messages > 0) {
            await refreshAll();
            break;
        }
        if (data.last_analysis_result && data.last_analysis_result.includes('エラー')) {
            break;
        }
    }
}

async function testChannel() {
    const btn = document.getElementById('testChannelBtn');
    btn.disabled = true;
    document.getElementById('adminStatus').textContent = '接続を確認中...';
    try {
        const resp = await fetch(`${API_BASE}/admin/test-channel`);
        const data = await resp.json();
        if (data.ok) {
            document.getElementById('adminStatus').textContent =
                `OK: ${data.channel_name} (直近30日: ${data.messages_in_last_30_days}件) - ${data.hint}`;
        } else {
            document.getElementById('adminStatus').textContent =
                `エラー: ${data.error}${data.hint ? ' → ' + data.hint : ''}`;
        }
    } catch (e) {
        document.getElementById('adminStatus').textContent = 'エラー: ' + e.message;
    }
    btn.disabled = false;
}

async function loadAdminStatus() {
    const data = await fetchJSON('/admin/status');
    if (!data) return;
    const parts = [];
    if (data.last_fetch) parts.push('取得: ' + new Date(data.last_fetch).toLocaleString('ja-JP'));
    if (data.last_analysis) parts.push('分析: ' + new Date(data.last_analysis).toLocaleString('ja-JP'));
    if (data.last_fetch_result) parts.push(data.last_fetch_result);
    if (data.last_analysis_result) parts.push(data.last_analysis_result);
    parts.push(`メッセージ: ${data.total_messages} (未分析: ${data.unanalyzed_messages})`);
    if (data.unanalyzed_messages > 0) parts.push('→ LLM分析を実行してください');
    document.getElementById('adminStatus').textContent = parts.join(' | ');
}

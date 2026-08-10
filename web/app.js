// app.js — 思维模型协作引擎验收页（纯 POST 模式 + 配置面板）
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var qInput = $('q');
  var askBtn = $('ask-btn');
  var progressEl = $('progress');
  var resultEl = $('result');
  var stageTip = $('stage-tip');
  var modeBadge = $('mode-badge');
  var configPanel = $('config-panel');
  var configToggle = $('config-toggle');

  var STAGES = ['start', 'router', 'nominator', 'experts', 'aggregator'];
  var TIPS = {
    start: '初始化编排…',
    router: '元框架卡评估关联度…',
    nominator: '提名应用层思维模型卡…',
    experts: '各专家并行思考中…',
    aggregator: '汇编整合最终方案…'
  };

  // ---- 配置常量 ----
  var CONFIG_KEY = 'llm_engine_config';

  var PROVIDER_META = {
    modelscope: { label: '魔搭 ModelScope' },
    deepseek: { label: 'DeepSeek' },
    siliconflow: { label: '硅基流动 SiliconFlow' }
  };

  var DEFAULT_CONFIG = {
    providers: {
      modelscope: {
        base_url: 'https://api-inference.modelscope.cn/v1',
        api_key: '',
        models: ['Qwen/Qwen2.5-72B-Instruct']
      },
      deepseek: {
        base_url: 'https://api.deepseek.com/v1',
        api_key: '',
        models: ['deepseek-chat', 'deepseek-reasoner']
      },
      siliconflow: {
        base_url: 'https://api.siliconflow.cn/v1',
        api_key: '',
        models: ['Qwen/Qwen2.5-72B-Instruct']
      }
    },
    roles: {
      router: 'deepseek/deepseek-chat',
      nominator: 'deepseek/deepseek-chat',
      expert: 'deepseek/deepseek-chat',
      aggregator: 'deepseek/deepseek-reasoner',
      baseline: 'deepseek/deepseek-chat'
    },
    expertModels: ['deepseek/deepseek-chat']
  };

  var ROLE_LABELS = {
    router: '路由评估',
    nominator: '提名',
    expert: '专家思考',
    aggregator: '汇编整合',
    baseline: '基线对比'
  };

  // ---- 配置管理 ----
  function loadConfig() {
    try {
      var saved = localStorage.getItem(CONFIG_KEY);
      if (saved) return JSON.parse(saved);
    } catch (e) {}
    return JSON.parse(JSON.stringify(DEFAULT_CONFIG));
  }

  function saveConfig(cfg) {
    localStorage.setItem(CONFIG_KEY, JSON.stringify(cfg));
  }

  function hasApiKey(cfg) {
    if (!cfg || !cfg.providers) return false;
    for (var k in cfg.providers) {
      if (cfg.providers[k].api_key) return true;
    }
    return false;
  }

  function renderConfigPanel() {
    var cfg = loadConfig();
    renderProviders(cfg);
    renderRoles(cfg);
  }

  function renderProviders(cfg) {
    var container = $('provider-list');
    container.innerHTML = '';
    Object.keys(cfg.providers).forEach(function (pname) {
      var p = cfg.providers[pname];
      var label = (PROVIDER_META[pname] || {}).label || pname;
      var card = document.createElement('div');
      card.className = 'provider-card';
      card.innerHTML =
        '<div class="provider-head">' +
          '<span class="provider-name">' + esc(label) + '</span>' +
          '<button class="test-btn" data-p="' + pname + '">测试连接</button>' +
        '</div>' +
        '<div class="provider-field">' +
          '<label>Base URL</label>' +
          '<input type="text" id="url-' + pname + '" value="' + esc(p.base_url || '') + '" placeholder="https://api.example.com/v1">' +
        '</div>' +
        '<div class="provider-field">' +
          '<label>API Key</label>' +
          '<input type="password" id="key-' + pname + '" value="' + esc(p.api_key || '') + '" placeholder="sk-...">' +
        '</div>' +
        '<div class="provider-field">' +
          '<label>模型名称（逗号分隔）</label>' +
          '<input type="text" id="models-' + pname + '" value="' + esc((p.models || []).join(', ')) + '" placeholder="model-name-1, model-name-2">' +
        '</div>' +
        '<span class="provider-status" id="status-' + pname + '"></span>';
      container.appendChild(card);
    });
    // 绑定测试按钮
    container.querySelectorAll('.test-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        testConnection(btn.dataset.p);
      });
    });
  }

  function buildRoleOptions(cfg, selected) {
    var options = '';
    Object.keys(cfg.providers).forEach(function (pname) {
      var p = cfg.providers[pname];
      var label = (PROVIDER_META[pname] || {}).label || pname;
      (p.models || []).forEach(function (model) {
        var val = pname + '/' + model;
        var sel = val === selected ? ' selected' : '';
        options += '<option value="' + esc(val) + '"' + sel + '>' + esc(label) + ' / ' + esc(model) + '</option>';
      });
    });
    return options;
  }

  function buildExpertCheckboxes(cfg) {
    var selected = cfg.expertModels || [];
    var html = '';
    Object.keys(cfg.providers).forEach(function (pname) {
      var p = cfg.providers[pname];
      var label = (PROVIDER_META[pname] || {}).label || pname;
      (p.models || []).forEach(function (model, mi) {
        var val = pname + '/' + model;
        var checked = selected.indexOf(val) >= 0 ? ' checked' : '';
        html += '<div class="expert-cb-item">' +
          '<input type="checkbox" class="expert-cb" id="expert-cb-' + pname + '-' + mi + '" value="' + esc(val) + '"' + checked + '>' +
          '<label for="expert-cb-' + pname + '-' + mi + '">' + esc(label) + ' / ' + esc(model) + '</label>' +
          '</div>';
      });
    });
    return html;
  }

  function renderRoles(cfg) {
    var container = $('role-list');
    container.innerHTML = '';
    var roleKeys = ['router', 'nominator', 'expert', 'aggregator', 'baseline'];
    roleKeys.forEach(function (rk) {
      var item = document.createElement('div');
      item.className = 'role-item';
      if (rk === 'expert') {
        item.innerHTML =
          '<label class="role-label">' + esc(ROLE_LABELS[rk] || rk) + '</label>' +
          '<div class="expert-checkboxes">' + buildExpertCheckboxes(cfg) + '</div>' +
          '<span class="expert-hint">勾选多个模型可增加思考多样性（轮询分配）</span>';
      } else {
        item.innerHTML =
          '<label class="role-label">' + esc(ROLE_LABELS[rk] || rk) + '</label>' +
          '<select class="role-select" id="role-' + rk + '">' +
            buildRoleOptions(cfg, cfg.roles[rk]) +
          '</select>';
      }
      container.appendChild(item);
    });
  }

  function collectConfigFromUI() {
    var cfg = { providers: {}, roles: {}, expertModels: [] };
    var saved = loadConfig();
    Object.keys(saved.providers).forEach(function (pname) {
      var urlEl = $('url-' + pname);
      var keyEl = $('key-' + pname);
      var modelsEl = $('models-' + pname);
      cfg.providers[pname] = {
        base_url: urlEl ? urlEl.value.trim() : '',
        api_key: keyEl ? keyEl.value.trim() : '',
        models: modelsEl ? modelsEl.value.trim().split(',').map(function (s) { return s.trim(); }).filter(Boolean) : []
      };
    });
    ['router', 'nominator', 'aggregator', 'baseline'].forEach(function (rk) {
      var el = $('role-' + rk);
      cfg.roles[rk] = el ? el.value : '';
    });
    // expert 角色：从复选框收集
    var expertChecks = document.querySelectorAll('.expert-cb:checked');
    var expertModels = [];
    expertChecks.forEach(function (cb) { expertModels.push(cb.value); });
    if (!expertModels.length) {
      // 至少选一个（fallback 到第一个可用模型）
      var firstCb = document.querySelector('.expert-cb');
      if (firstCb) { expertModels.push(firstCb.value); firstCb.checked = true; }
    }
    cfg.expertModels = expertModels;
    cfg.roles.expert = expertModels[0] || '';
    return cfg;
  }

  function testConnection(pname) {
    var urlEl = $('url-' + pname);
    var keyEl = $('key-' + pname);
    var modelsEl = $('models-' + pname);
    var statusEl = $('status-' + pname);
    var baseUrl = urlEl.value.trim();
    var apiKey = keyEl.value.trim();
    var models = modelsEl.value.trim().split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    var model = models[0] || '';

    if (!baseUrl || !apiKey || !model) {
      statusEl.textContent = '请填写完整后再测试';
      statusEl.className = 'provider-status err';
      return;
    }

    statusEl.textContent = '测试中…';
    statusEl.className = 'provider-status testing';

    fetch('/test-connection', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_url: baseUrl, api_key: apiKey, model: model })
    })
    .then(function (r) { return r.json(); })
    .then(function (result) {
      if (result.ok) {
        statusEl.textContent = '连接成功 ' + result.latency_ms + 'ms';
        statusEl.className = 'provider-status ok';
      } else {
        statusEl.textContent = '失败: ' + (result.error || '未知错误');
        statusEl.className = 'provider-status err';
      }
    })
    .catch(function (err) {
      statusEl.textContent = '请求失败: ' + (err.message || err);
      statusEl.className = 'provider-status err';
    });
  }

  // ---- 初始化 ----
  renderConfigPanel();
  updateModeBadge();

  function updateModeBadge() {
    var cfg = loadConfig();
    if (hasApiKey(cfg)) {
      modeBadge.textContent = '待验证';
      modeBadge.className = 'badge live';
    } else {
      modeBadge.textContent = 'Mock 模式';
      modeBadge.className = 'badge mock';
    }
  }

  document.querySelectorAll('.chip[data-q]').forEach(function (chip) {
    chip.addEventListener('click', function () {
      qInput.value = chip.dataset.q;
      qInput.focus();
    });
  });

  askBtn.addEventListener('click', submit);
  qInput.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      submit();
    }
  });

  configToggle.addEventListener('click', function () {
    configPanel.classList.toggle('hidden');
  });

  $('config-save').addEventListener('click', function () {
    var cfg = collectConfigFromUI();
    saveConfig(cfg);
    renderRoles(cfg);
    updateModeBadge();
    var btn = $('config-save');
    var original = btn.textContent;
    btn.textContent = '已保存';
    setTimeout(function () { btn.textContent = original; }, 1500);
  });

  $('config-reset').addEventListener('click', function () {
    localStorage.removeItem(CONFIG_KEY);
    renderConfigPanel();
    updateModeBadge();
  });

  // ---- 提交 ----
  var progressTimer = null;
  var progressIdx = 0;
  var elapsedTimer = null;

  function startElapsedTimer() {
    var elapsed = 0;
    elapsedTimer = setInterval(function () {
      elapsed++;
      stageTip.textContent = '汇编大模型正在整合各专家方案… 已等待 ' + elapsed + 's';
    }, 1000);
  }

  function stopElapsedTimer() {
    if (elapsedTimer) { clearInterval(elapsedTimer); elapsedTimer = null; }
  }

  function submit() {
    var q = (qInput.value || '').trim();
    if (!q) { qInput.focus(); return; }

    // UI 切换到加载态
    askBtn.disabled = true;
    askBtn.querySelector('span').textContent = '思考中…';
    resultEl.classList.add('hidden');
    progressEl.classList.remove('hidden');
    resetStages();
    clearError();

    // 模拟进度推进（每 3s 推进一个阶段，最多到 aggregator 等待）
    progressIdx = 0;
    activateStage('start');
    progressTimer = setInterval(function () {
      progressIdx++;
      if (progressIdx < STAGES.length) {
        activateStage(STAGES[progressIdx]);
      } else {
        // 停在最后一个阶段，启动计时器
        clearInterval(progressTimer);
        progressTimer = null;
        startElapsedTimer();
      }
    }, 3000);

    // 从 localStorage 读取配置
    var cfg = loadConfig();

    // 发送 POST 请求
    fetch('/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: q, baseline: true, config: cfg })
    })
    .then(function (r) {
      if (!r.ok) {
        return r.json().catch(function () { return {}; }).then(function (errBody) {
          throw new Error(errBody.error || ('HTTP ' + r.status));
        });
      }
      return r.json();
    })
    .then(function (result) {
      if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
      stopElapsedTimer();
      if (result.error) {
        showError(result.error);
        finishLoading(null);
        return;
      }
      // 所有阶段标记完成
      STAGES.forEach(function (s) { markDone(s); });
      stageTip.textContent = '完成！';
      renderResult(result);
      finishLoading(result.mock);
    })
    .catch(function (err) {
      if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
      stopElapsedTimer();
      showError('请求失败：' + (err.message || err));
      finishLoading(null);
    });

    // 超时保护
    setTimeout(function () {
      if (askBtn.disabled && (progressTimer || elapsedTimer)) {
        if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
        stopElapsedTimer();
        showError('请求超时（5分钟），请重试');
        finishLoading(null);
      }
    }, 300000);
  }

  // ---- 阶段状态 ----
  function resetStages() {
    STAGES.forEach(function (s) {
      var el = document.querySelector('.stage[data-s="' + s + '"]');
      if (el) el.classList.remove('active', 'done');
    });
  }

  function activateStage(stage) {
    var idx = STAGES.indexOf(stage);
    if (idx < 0) return;
    for (var i = 0; i < idx; i++) markDone(STAGES[i]);
    var el = document.querySelector('.stage[data-s="' + stage + '"]');
    if (el) { el.classList.remove('done'); el.classList.add('active'); }
    if (TIPS[stage]) stageTip.textContent = TIPS[stage];
  }

  function markDone(stage) {
    var el = document.querySelector('.stage[data-s="' + stage + '"]');
    if (el) { el.classList.remove('active'); el.classList.add('done'); }
  }

  // ---- 结果渲染 ----
  function renderResult(result) {
    setTimeout(function () {
      progressEl.classList.add('hidden');
      resultEl.classList.remove('hidden');
    }, 400);

    // 路由结果
    var metaScores = (result.router && result.router.metaScores) || [];
    renderRouterChips(metaScores);

    // 激活的模型卡
    renderActivated(result.activatedMeta || [], result.activatedApps || []);

    // 专家方案
    renderProposals(result.expertProposals || []);

    // 最终汇编
    $('final').textContent = result.finalAnswer || '（无汇编结果）';

    // 基线对比
    $('baseline').textContent = result.baselineAnswer || '（未生成基线）';

    // 用量
    renderUsage(result.usage || {}, result.mock);
  }

  function renderRouterChips(all) {
    var container = $('router-chips');
    container.innerHTML = '';
    all.forEach(function (m) {
      var div = document.createElement('div');
      div.className = 'mchip ' + (m.activated ? 'on' : 'off');
      var dots = '';
      var filled = Math.round((m.score || 0) / 2);
      for (var i = 0; i < 5; i++) dots += (i < filled ? '\u25CF' : '\u25CB');
      div.innerHTML =
        '<span class="mn">' + esc(m.id) + ' ' + esc(m.name) + '</span>' +
        '<span class="ms">' + dots + ' ' + (m.score || 0) + '/10 \u00b7 ' + esc(m.reason || '') + '</span>';
      container.appendChild(div);
    });
  }

  function renderActivated(metaCards, appCards) {
    var container = $('activated');
    container.innerHTML = '';
    if (!metaCards.length && !appCards.length) {
      container.innerHTML = '<p style="color:var(--text-3);font-size:13px;padding:0 4px">\u65e0\u6fc0\u6d3b\u6a21\u578b\u5361</p>';
      return;
    }
    metaCards.forEach(function (m) {
      var d = document.createElement('div');
      d.className = 'acard';
      d.innerHTML = esc(m.id) + ' ' + esc(m.name) +
        '<small>\u5143\u6846\u67b6 \u00b7 \u5206\u6570 ' + (m.score || 0) + ' \u00b7 ' + esc(m.reason || '') + '</small>';
      container.appendChild(d);
    });
    appCards.forEach(function (a) {
      var d = document.createElement('div');
      d.className = 'acard';
      d.style.background = 'rgba(102,181,255,.06)';
      d.style.borderColor = 'var(--blue-4)';
      d.innerHTML = esc(a.id) + ' ' + esc(a.name) +
        '<small>\u5e94\u7528\u5c42 \u00b7 ' + esc(a.reason || '') + '</small>';
      container.appendChild(d);
    });
    if (!appCards.length && metaCards.length) {
      var hint = document.createElement('p');
      hint.style.cssText = 'color:var(--text-3);font-size:12px;padding:4px;grid-column:1/-1';
      hint.textContent = '\u672c\u6b21\u672a\u63d0\u540d\u5e94\u7528\u5c42\u5361\uff08\u5143\u5361\u5df2\u5360\u6ee1\u540d\u989d\uff09\uff0c\u5168\u90e8\u7531\u5143\u6846\u67b6\u5361\u62c5\u4efb\u4e13\u5bb6';
      container.appendChild(hint);
    }
  }

  function renderProposals(proposals) {
    var container = $('proposals');
    container.innerHTML = '';
    if (!proposals.length) {
      container.innerHTML = '<p style="color:var(--text-3);font-size:13px;padding:0 4px">\u65e0\u4e13\u5bb6\u63d0\u6848</p>';
      return;
    }
    proposals.forEach(function (p, i) {
      var isFailed = (p.content || '').indexOf('[专家调用失败]') === 0;
      var card = document.createElement('div');
      card.className = 'prop-card' + (i === 0 && !isFailed ? ' open' : '') + (isFailed ? ' failed' : '');
      var head = document.createElement('div');
      head.className = 'prop-head';
      var modelTag = p.model ? '<span class="pm">' + esc(p.model) + '</span>' : '';
      var failTag = isFailed ? '<span class="fail-tag">调用失败</span>' : '';
      head.innerHTML =
        '<span class="pn">' + esc(p.name) + '</span>' +
        '<span style="display:flex;align-items:center;gap:8px">' +
        failTag +
        modelTag +
        '<span class="pid">' + esc(p.cardId) + '</span>' +
        '<svg viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg></span>';
      var body = document.createElement('div');
      body.className = 'prop-body';
      body.textContent = p.content || '';
      head.addEventListener('click', function () { card.classList.toggle('open'); });
      card.appendChild(head);
      card.appendChild(body);
      container.appendChild(card);
    });
  }

  function renderUsage(usage, isMock) {
    var container = $('usage');
    var items = [
      { v: usage.calls || 0, l: 'LLM \u8c03\u7528\u6b21\u6570' },
      { v: usage.total_tokens || 0, l: '\u603b Token' },
      { v: ((usage.wall_ms || 0) / 1000).toFixed(1) + 's', l: '\u603b\u8017\u65f6' }
    ];
    if (isMock !== null && isMock !== undefined) {
      items.push({ v: isMock ? 'Mock' : 'Live', l: '\u8fd0\u884c\u6a21\u5f0f' });
    }
    container.innerHTML = items.map(function (it) {
      return '<div class="u"><div class="uv">' + esc(it.v) + '</div><div class="ul">' + esc(it.l) + '</div></div>';
    }).join('');
  }

  // ---- 工具 ----
  function esc(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function showError(msg) {
    stageTip.textContent = '';
    var existing = document.querySelector('.err-msg');
    if (existing) existing.remove();
    var errDiv = document.createElement('p');
    errDiv.className = 'err-msg';
    errDiv.style.cssText = 'color:var(--red);font-size:13px;padding:0 4px';
    errDiv.textContent = msg;
    stageTip.parentNode.appendChild(errDiv);
  }

  function clearError() {
    var errEl = document.querySelector('.err-msg');
    if (errEl) errEl.remove();
  }

  function finishLoading(isMock) {
    askBtn.disabled = false;
    askBtn.querySelector('span').textContent = '提问';
    if (isMock === true) {
      modeBadge.textContent = 'Mock 模式';
      modeBadge.className = 'badge mock';
    } else if (isMock === false) {
      modeBadge.textContent = 'Live 模式';
      modeBadge.className = 'badge live';
    }
  }
})();

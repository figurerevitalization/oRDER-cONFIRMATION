import { useState, useRef, useEffect } from 'react';
import {
  Bot, Play, Square, Terminal, CheckCircle2, AlertCircle,
  Clock, Eye, EyeOff, RotateCcw, FileText, Zap, Activity,
  PhoneCall, SendHorizonal, Copy, ClipboardCheck, ClipboardPaste, X
} from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import messagesData from '../../messages.json';
import './index.css';

const templates = messagesData.templates || [];

function App() {
  const [orderIds, setOrderIds]           = useState('');
  const [overridePhone, setOverridePhone] = useState('');
  const [showImportModal, setShowImportModal] = useState(false);
  const [pastedJson, setPastedJson]           = useState('');
  const [copyFeedback, setCopyFeedback]       = useState(false);
  const [isRunning, setIsRunning]         = useState(false);
  const [selectedTemplate, setSelectedTemplate] = useState(templates[0]?.id || 1);

  // Detect single-order mode (non-empty lines count)
  const isSingleOrder = orderIds.trim().split('\n').filter(l => l.trim()).length === 1;
  const [exceptions, setExceptions]       = useState([]);
  const [manualPhones, setManualPhones]   = useState({});
  const [pendingReviews, setPendingReviews] = useState([]);
  const [reviewPhones, setReviewPhones]   = useState({});

  const [delay,    setDelay]    = useState(3);
  const [headless, setHeadless] = useState(false);
  const [retry,    setRetry]    = useState(true);
  const [testMode, setTestMode] = useState(false);

  const [logs, setLogs] = useState([
    { id: 1, type: 'info', text: 'Dashboard initialized. Awaiting API connection...', time: new Date().toLocaleTimeString() }
  ]);
  const terminalRef   = useRef(null);
  const isRunningRef  = useRef(isRunning);

  useEffect(() => { isRunningRef.current = isRunning; }, [isRunning]);

  useEffect(() => {
    if (terminalRef.current) {
      terminalRef.current.scrollTop = terminalRef.current.scrollHeight;
    }
  }, [logs]);

  const addLog = (type, text) =>
    setLogs(prev => [...prev, { id: Date.now() + Math.random(), type, text, time: new Date().toLocaleTimeString() }]);

  // SSE log stream
  useEffect(() => {
    const es = new EventSource('http://localhost:8000/api/logs');
    es.onmessage = (e) => {
      const data = e.data;
      if (!data) return;

      const type =
        data.includes('🧨') || data.includes('❌') || data.includes('⚠️') ? 'error'
        : data.includes('✅') || data.includes('🎉') ? 'success'
        : 'info';

      addLog(type, data);

      if (data.includes('🎉 Automation cycle completely finished!') ||
          data.includes('🧨 Engine Critical') ||
          data.includes('🛑 Automation stop requested') ||
          data.includes('🛑 Automation stopped')) {
        setIsRunning(false);
        isRunningRef.current = false;
      }
    };
    es.onerror = () => {};
    return () => es.close();
  }, []);

  // Status polling
  useEffect(() => {
    const sync = async () => {
      try {
        const res = await fetch('http://localhost:8000/api/status');
        if (res.ok) {
          const d = await res.json();
          setIsRunning(d.is_running);
          isRunningRef.current = d.is_running;
          if (d.exceptions) setExceptions(d.exceptions);
          if (d.pending_review) {
            setPendingReviews(d.pending_review);
            setReviewPhones(prev => {
              const newPhones = { ...prev };
              d.pending_review.forEach(p => {
                if (newPhones[p.batch_id] === undefined) {
                  newPhones[p.batch_id] = p.fetched_phone || '';
                }
              });
              return newPhones;
            });
          }
        }
      } catch {}
    };
    sync();
    const iv = setInterval(sync, 3000);
    return () => clearInterval(iv);
  }, []);

  const handleStart = async () => {
    if (!orderIds.trim()) { addLog('error', '⚠️ Please enter at least one Order ID.'); return; }
    setIsRunning(true);
    isRunningRef.current = true;
    addLog('info', 'Submitting batch to Python Backend...');
    try {
      const res = await fetch('http://localhost:8000/api/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          order_ids:    orderIds,
          template_id:  selectedTemplate,
          delay,
          headless,
          retry,
          test_mode:    testMode,
          // Only send override if user filled it in single-order mode
          manual_phone: isSingleOrder ? overridePhone.trim() : ''
        })
      });
      if (!res.ok) { addLog('error', '❌ Failed to connect to backend (Status: ' + res.status + ')'); setIsRunning(false); }
    } catch {
      addLog('error', '❌ Connection error: Ensure FastAPI is running on port 8000.');
      setIsRunning(false); isRunningRef.current = false;
    }
  };

  const handleStop = async () => {
    addLog('info', '🛑 Sending stop signal to backend...');
    try {
      const res = await fetch('http://localhost:8000/api/stop', { method: 'POST' });
      if (res.ok) addLog('info', 'Waiting for current operation to halt...');
      else addLog('error', '❌ Backend failed to acknowledge stop signal.');
    } catch { addLog('error', '❌ Connection error: Could not reach backend to stop.'); }
  };

  const handleSendApproved = async (batchId = null) => {
    let itemsToSend = [];
    if (batchId) {
      itemsToSend.push({ batch_id: batchId, phone: reviewPhones[batchId] || '' });
    } else {
      itemsToSend = pendingReviews.map(p => ({
        batch_id: p.batch_id,
        phone: reviewPhones[p.batch_id] || ''
      }));
    }

    // Validate
    const invalid = itemsToSend.find(i => i.phone.replace(/\D/g, '').length < 10);
    if (invalid) {
      addLog('error', `⚠️ Ensure all selected orders have a valid 10-digit phone number.`);
      return;
    }

    addLog('info', `🚀 Dispatching ${itemsToSend.length} approved order(s)...`);

    try {
      const res = await fetch('http://localhost:8000/api/send-approved', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ 
          items: itemsToSend,
          test_mode: testMode
        })
      });
      if (res.ok) {
        setPendingReviews(prev => prev.filter(p => !itemsToSend.find(i => i.batch_id === p.batch_id)));
      } else {
        addLog('error', '❌ Failed to dispatch approved orders.');
      }
    } catch {
      addLog('error', '❌ Connection error during dispatch.');
    }
  };

  const handleClearPending = async () => {
    try {
      await fetch('http://localhost:8000/api/clear-pending', { method: 'POST' });
      setPendingReviews([]);
      addLog('info', '🗑️ Cleared pending reviews.');
    } catch {}
  };

  const handleManualSend = async (orderId) => {
    const phone = manualPhones[orderId];

    if (!phone || phone.replace(/\D/g, '').length < 10) {
      addLog('error', `⚠️ Enter a valid 10-digit phone number for ${orderId}`);
      return;
    }

    if (isRunning) {
      addLog('error', '⚠️ Automation is already running. Wait for it to finish first.');
      return;
    }

    addLog('info', `📱 Sending manual correction for ${orderId} → ${phone}...`);

    try {
      const res = await fetch('http://localhost:8000/api/send-manual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          order_id:    orderId,
          phone:       phone,
          template_id: selectedTemplate,
          delay:       1,
          headless:    headless,
          test_mode:   testMode,
        })
      });

      const data = await res.json();

      if (!res.ok || data.status === 'error') {
        addLog('error', `❌ ${data.message || 'Failed to send manual correction.'}`);
      } else {
        // Optimistically remove from the list; backend will clean cache too
        setExceptions(prev => prev.filter(ex => ex.order_id !== orderId));
        addLog('success', `✅ Manual send triggered for ${orderId} → ${data.phone}`);
      }
    } catch {
      addLog('error', '❌ Connection error during manual send. Is the backend running?');
    }
  };

  const handleCopyPrompt = () => {
    if (!orderIds.trim()) {
      addLog('error', '⚠️ Please enter at least one Order ID first.');
      return;
    }
    const cleanIds = orderIds.split('\n')
      .map(id => id.trim())
      .filter(id => id)
      .map(id => id.startsWith('#') ? id : '#' + id)
      .join(', ');

    const promptText = `Extract details for order(s): ${cleanIds}.
If the phone number is missing from the contact information, please scrape/extract it from the shipping details/address.
Return ONLY a valid JSON list of objects (no markdown blocks, no conversational preamble or extra explanation).
Each object in the JSON list MUST match this exact schema format:
[
  {
    "order_id": "#2145",
    "customer_name": "Ishita Mahato",
    "phone": "+916294426810",
    "amount": "₹703.89",
    "date": "2026-05-18",
    "address": "Panjipara babupara, Panjipara, West Bengal, 733208, India"
  }
]`;

    navigator.clipboard.writeText(promptText)
      .then(() => {
        setCopyFeedback(true);
        addLog('success', '📋 Copied Sidekick query prompt to clipboard!');
        setTimeout(() => setCopyFeedback(false), 2000);
      })
      .catch(() => {
        addLog('error', '❌ Failed to copy to clipboard.');
      });
  };

  const handleAutoQuerySidekick = async () => {
    if (!orderIds.trim()) {
      addLog('error', '⚠️ Please enter at least one Order ID first.');
      return;
    }
    setIsRunning(true);
    addLog('info', '🤖 Launching Shopify browser to post query to Sidekick...');
    try {
      const res = await fetch('http://localhost:8000/api/post-to-sidekick', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ order_ids: orderIds })
      });
      const data = await res.json();
      if (res.ok && data.status !== 'error') {
        addLog('success', '✅ Posted query to Sidekick! Please copy Sidekick\'s JSON response from the Chrome window and click Import.');
        setShowImportModal(true);
      } else {
        addLog('error', `❌ Failed to query Sidekick: ${data.message || 'Unknown error'}`);
        setIsRunning(false);
      }
    } catch {
      addLog('error', '❌ Connection error: Could not reach backend to query Sidekick.');
      setIsRunning(false);
    }
  };

  const handleImportJson = async () => {
    if (!pastedJson.trim()) {
      addLog('error', '⚠️ Please paste a JSON response first.');
      return;
    }
    try {
      const res = await fetch('http://localhost:8000/api/import-json', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          json_data: pastedJson,
          template_id: selectedTemplate,
          delay,
          headless,
          test_mode: testMode
        })
      });
      const data = await res.json();
      if (res.ok && (data.status === 'success' || data.status === 'warning')) {
        if (data.status === 'warning') {
          addLog('error', `⚠️ ${data.message}`);
        } else {
          addLog('success', `✅ ${data.message}`);
        }
        setShowImportModal(false);
        setPastedJson('');
        // Trigger status sync immediately
        const syncRes = await fetch('http://localhost:8000/api/status');
        if (syncRes.ok) {
          const d = await syncRes.json();
          if (d.exceptions) setExceptions(d.exceptions);
          if (d.pending_review) {
            setPendingReviews(d.pending_review);
            setReviewPhones(prev => {
              const newPhones = { ...prev };
              d.pending_review.forEach(p => {
                if (newPhones[p.batch_id] === undefined) {
                  newPhones[p.batch_id] = p.fetched_phone || '';
                }
              });
              return newPhones;
            });
          }
        }
      } else {
        addLog('error', `❌ ${data.message || 'Import failed.'}`);
      }
    } catch {
      addLog('error', '❌ Connection error: Could not reach backend to import.');
    }
  };

  const handleResetSystem = async () => {
    if (!window.confirm('Are you sure you want to reset the system to brand new? This will clear all pending reviews, manual corrections, and live logs.')) {
      return;
    }
    try {
      const res = await fetch('http://localhost:8000/api/reset', { method: 'POST' });
      if (res.ok) {
        setPendingReviews([]);
        setExceptions([]);
        setReviewPhones({});
        setOrderIds('');
        setOverridePhone('');
        setLogs([]);
        addLog('success', '🧹 System successfully reset to brand new state.');
      } else {
        addLog('error', '❌ Failed to reset system.');
      }
    } catch {
      addLog('error', '❌ Connection error: Could not reach backend to reset.');
    }
  };

  const logIcon = (type) => {
    if (type === 'success') return <CheckCircle2 size={13} color="var(--success)" />;
    if (type === 'error')   return <AlertCircle  size={13} color="var(--error)"   />;
    return <span style={{ width: 13, height: 13, display: 'inline-block' }} />;
  };

  const [botFrame, setBotFrame] = useState(1);
  
  useEffect(() => {
    const interval = setInterval(() => {
      setBotFrame(prev => prev === 1 ? 2 : 1);
    }, 350); // 350ms per frame = 700ms full cycle
    return () => clearInterval(interval);
  }, []);

  return (
    <div className="dashboard">

      {/* ── LEFT SIDEBAR ──────────────────────────────── */}
      <motion.aside
        className="sidebar"
        initial={{ opacity: 0, x: -24 }}
        animate={{ opacity: 1, x: 0 }}
        transition={{ duration: 0.5, ease: 'easeOut' }}
      >
        {/* Header */}
        <div className="sidebar-header">
          <div className="brand">
            <img 
              src={`/${botFrame}.png`} 
              alt="Bot" 
              className="brand-anim-img"
            />
            <div className="brand-text">
              <h1>WhatsApp Bot</h1>
              <p>Order Automation Engine</p>
            </div>
          </div>

          <div className={`status-pill ${isRunning ? 'running' : 'idle'}`}>
            <span className="status-dot" />
            {isRunning ? 'Automation Running' : 'Idle'}
          </div>
        </div>

        {/* Scrollable body */}
        <div className="sidebar-body">

          {/* Template */}
          <div>
            <div className="section-label"><FileText size={12} /> Message Template</div>
            <div className="select-wrapper">
              <select
                className="styled-select"
                value={selectedTemplate}
                onChange={e => setSelectedTemplate(Number(e.target.value))}
                disabled={isRunning}
              >
                {templates.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
              </select>
            </div>
          </div>

          {/* Order IDs */}
          <div>
            <div className="section-label"><Zap size={12} /> Shopify Order IDs</div>
            <textarea
              className="order-textarea"
              placeholder={'#2135\n#2136\n#2137'}
              value={orderIds}
              onChange={e => setOrderIds(e.target.value)}
              disabled={isRunning}
            />

            {/* Quick Manual AI Import Helper */}
            <div className="manual-import-helper" style={{ marginTop: '10px' }}>
              <div className="sidekick-buttons-row" style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <button
                  type="button"
                  className="btn-sidekick-action copy"
                  onClick={handleCopyPrompt}
                  disabled={!orderIds.trim() || isRunning}
                  style={{ width: '100%', justifyContent: 'center' }}
                >
                  {copyFeedback ? <ClipboardCheck size={13} /> : <Copy size={13} />}
                  {copyFeedback ? 'Prompt Copied' : 'Copy Sidekick Prompt'}
                </button>
                <button
                  type="button"
                  className="btn-sidekick-action paste"
                  onClick={handleAutoQuerySidekick}
                  disabled={!orderIds.trim() || isRunning}
                  style={{ width: '100%', justifyContent: 'center', background: 'rgba(20, 184, 166, 0.1)', border: '1px solid rgba(20, 184, 166, 0.3)', color: 'var(--teal)' }}
                >
                  <Bot size={13} />
                  Auto-Query Sidekick
                </button>
              </div>
            </div>

            {/* Manual phone — single order only */}
            <AnimatePresence>
              {isSingleOrder && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  exit={{ opacity: 0, height: 0 }}
                  transition={{ duration: 0.2 }}
                  style={{ overflow: 'hidden', marginTop: 10 }}
                >
                  <div className="override-phone-block">
                    <div className="section-label" style={{ marginBottom: 6 }}>
                      <PhoneCall size={12} />
                      Manual Phone Override
                      <span className="optional-badge">optional</span>
                    </div>
                    <input
                      className="override-phone-input"
                      placeholder="Leave empty to auto-fetch from Shopify"
                      value={overridePhone}
                      onChange={e => setOverridePhone(e.target.value)}
                      disabled={isRunning}
                    />
                    {overridePhone.trim() && (
                      <p className="override-hint">
                        ✦ All other order details will still be fetched from Shopify. Only the phone number will use this value.
                      </p>
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>

          {/* Settings */}
          <div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
              <div className="section-label" style={{ marginBottom: 0 }}><Activity size={12} /> Configuration</div>
              <button 
                type="button" 
                className="btn-ghost" 
                onClick={handleResetSystem}
                style={{ 
                  padding: '3px 8px', 
                  fontSize: '0.65rem', 
                  border: '1px solid rgba(239, 68, 68, 0.25)', 
                  borderRadius: 'var(--radius-sm)',
                  color: 'var(--error)',
                  background: 'rgba(239, 68, 68, 0.05)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '4px'
                }}
              >
                <RotateCcw size={10} /> Reset System
              </button>
            </div>
            <div className="settings-block">

              <div className="setting-row">
                <div className="section-label" style={{ marginBottom: 0 }}><Clock size={11} /> Message Delay</div>
                <div className="pill-group">
                  <button className={`pill ${delay === 1 ? 'active' : ''}`} onClick={() => setDelay(1)} disabled={isRunning}><Zap size={11} /> Fast (1s)</button>
                  <button className={`pill ${delay === 3 ? 'active' : ''}`} onClick={() => setDelay(3)} disabled={isRunning}>Normal (3s)</button>
                  <button className={`pill ${delay === 5 ? 'active' : ''}`} onClick={() => setDelay(5)} disabled={isRunning}>Safe (5s)</button>
                </div>
              </div>

              <div className="setting-row">
                <div className="section-label" style={{ marginBottom: 0 }}><Eye size={11} /> Browser Mode</div>
                <div className="pill-group">
                  <button className={`pill ${!headless ? 'active-teal' : ''}`} onClick={() => setHeadless(false)} disabled={isRunning}><Eye size={11} /> Visible</button>
                  <button className={`pill ${headless ? 'active' : ''}`}  onClick={() => setHeadless(true)}  disabled={isRunning}><EyeOff size={11} /> Headless</button>
                  <button className={`pill ${retry ? 'active-teal' : ''}`} onClick={() => setRetry(!retry)} disabled={isRunning}><RotateCcw size={11} /> Retry: {retry ? 'ON' : 'OFF'}</button>
                </div>
              </div>

              <div className="setting-row">
                <div className="pill-group">
                  <button
                    className={`pill ${testMode ? 'active-warning' : ''}`}
                    onClick={() => setTestMode(!testMode)}
                    disabled={isRunning}
                  >
                    <Bot size={11} /> Test Mode: {testMode ? 'ON' : 'OFF'}
                  </button>
                </div>
              </div>

            </div>
          </div>

        </div>

        {/* ── Footer (action buttons + corrections) ── */}
        <div className="sidebar-footer">

          {isRunning && (
            <div className="processing-indicator">
              <div className="spinner" />
              <span className="pulsing">Processing active queue...</span>
            </div>
          )}

           {isRunning ? (
            <button
              className="btn-primary stop"
              onClick={handleStop}
            >
              <Square size={18} fill="currentColor" /> Stop Sending
            </button>
          ) : pendingReviews.length > 0 ? (
            <button
              className="btn-primary start"
              onClick={() => handleSendApproved(null)}
            >
              <SendHorizonal size={18} fill="currentColor" /> Send All Approved
            </button>
          ) : (
            <button
              className="btn-primary start"
              onClick={() => setShowImportModal(true)}
            >
              <ClipboardPaste size={18} /> Import Sidekick JSON
            </button>
          )}

          {/* Pending Review Section */}
          <AnimatePresence>
            {pendingReviews.length > 0 && (
              <motion.div
                className="correction-panel"
                initial={{ opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: 'auto' }}
                exit={{ opacity: 0, height: 0 }}
                transition={{ duration: 0.25 }}
              >
                <div className="correction-header review-header">
                  <div className="correction-title">
                    <Eye size={13} style={{ color: 'var(--accent)' }} />
                    Review & Dispatch ({pendingReviews.length})
                  </div>
                  <button className="btn-ghost" onClick={handleClearPending}>
                    <RotateCcw size={10} /> Clear all
                  </button>
                </div>

                <div className="correction-list review-list">
                  {pendingReviews.map(p => (
                    <div key={p.batch_id} className="correction-card review-card">
                      <div className="correction-order">
                        <span className="correction-order-id">{p.order_id_display}</span>
                        <span className="correction-reason-badge review-badge">{p.customer_name}</span>
                      </div>
                      <div className="correction-input-row">
                        <input
                          className="correction-input"
                          placeholder="Phone number..."
                          value={reviewPhones[p.batch_id] || ''}
                          onChange={e => setReviewPhones(prev => ({ ...prev, [p.batch_id]: e.target.value }))}
                          disabled={isRunning}
                        />
                        <button
                          className="btn-send"
                          onClick={() => handleSendApproved(p.batch_id)}
                          disabled={isRunning || (reviewPhones[p.batch_id] || '').replace(/\D/g, '').length < 10}
                        >
                          <SendHorizonal size={12} /> Send
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Manual Correction Section */}
          <AnimatePresence>
            {exceptions.length > 0 && (
              <motion.div
                className="correction-panel"
                initial={{ opacity: 0, height: 0 }}
                animate={{ opacity: 1, height: 'auto' }}
                exit={{ opacity: 0, height: 0 }}
                transition={{ duration: 0.25 }}
              >
                <div className="correction-header">
                  <div className="correction-title">
                    <PhoneCall size={13} />
                    Manual Correction ({exceptions.length})
                  </div>
                  <button className="btn-ghost" onClick={() => setExceptions([])}>
                    <RotateCcw size={10} /> Clear all
                  </button>
                </div>

                <div className="correction-list">
                  {exceptions.map(ex => (
                    <div key={ex.order_id} className="correction-card">
                      <div className="correction-order">
                        <span className="correction-order-id">#{ex.order_id}</span>
                        <span className="correction-reason-badge">
                          {ex.reason === 'phone_missing' ? 'No Phone' : 'Invalid #'}
                        </span>
                      </div>
                      <div className="correction-input-row">
                        <input
                          className="correction-input"
                          placeholder="+91 98000 00000"
                          value={manualPhones[ex.order_id] || ''}
                          onChange={e => setManualPhones(prev => ({ ...prev, [ex.order_id]: e.target.value }))}
                        />
                        <button
                          className="btn-send"
                          onClick={() => handleManualSend(ex.order_id)}
                          disabled={isRunning}
                        >
                          <SendHorizonal size={12} /> Send
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </motion.div>
            )}
          </AnimatePresence>

        </div>
      </motion.aside>

      {/* ── RIGHT LOG PANEL ───────────────────────────── */}
      <motion.main
        className="log-panel"
        initial={{ opacity: 0, x: 24 }}
        animate={{ opacity: 1, x: 0 }}
        transition={{ duration: 0.5, ease: 'easeOut', delay: 0.08 }}
      >
        <div className="log-header">
          <div className="log-header-title">
            <div className="log-header-icon">
              <Terminal size={18} color="var(--teal)" />
            </div>
            <div>
              <h2>Live Activity Logs</h2>
              <p>Real-time output from the automation engine</p>
            </div>
          </div>
          <span className="log-count">{logs.length} entries</span>
        </div>

        <div className="terminal" ref={terminalRef}>
          {logs.length === 0 ? (
            <div className="terminal-empty">
              <Terminal size={40} />
              <p>No activity yet. Start the automation to see logs here.</p>
            </div>
          ) : (
            <AnimatePresence initial={false}>
              {logs.map(log => (
                <motion.div
                  key={log.id}
                  className="log-entry"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.2 }}
                >
                  <span className="log-ts">{log.time}</span>
                  <span className="log-icon">{logIcon(log.type)}</span>
                  <span className={`log-body ${log.type}`}>{log.text}</span>
                </motion.div>
              ))}
            </AnimatePresence>
          )}
        </div>
      </motion.main>

      {/* ── IMPORT MODAL ──────────────────────────────── */}
      <AnimatePresence>
        {showImportModal && (
          <motion.div
            className="modal-overlay"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
          >
            <motion.div
              className="modal-content"
              initial={{ scale: 0.95, y: 15 }}
              animate={{ scale: 1, y: 0 }}
              exit={{ scale: 0.95, y: 15 }}
              transition={{ type: 'spring', damping: 25, stiffness: 350 }}
            >
              <div className="modal-header">
                <div className="modal-title-group">
                  <ClipboardPaste size={18} color="var(--teal)" />
                  <h3>Paste Shopify Sidekick JSON</h3>
                </div>
                <button className="btn-close-modal" onClick={() => setShowImportModal(false)}>
                  <X size={16} />
                </button>
              </div>

              <div className="modal-body">
                <p className="modal-instructions">
                  Paste the JSON response from Shopify's Sidekick below to instantly queue orders for review without launching browser automation.
                </p>
                <textarea
                  className="modal-textarea"
                  placeholder='[\n  {\n    "customer_name": "John Doe",\n    "phone": "+919876543210",\n    "amount": "₹1,250.00",\n    "order_id": "#1234"\n  }\n]'
                  value={pastedJson}
                  onChange={e => setPastedJson(e.target.value)}
                />
              </div>

              <div className="modal-footer">
                <button className="btn-cancel" onClick={() => setShowImportModal(false)}>
                  Cancel
                </button>
                <button
                  className="btn-import-action"
                  onClick={handleImportJson}
                  disabled={!pastedJson.trim()}
                >
                  Parse & Load Orders
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

    </div>
  );
}

export default App;

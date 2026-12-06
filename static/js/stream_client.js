export function createStreamClient(store) {
  let eventSource = null;

  function disconnect() {
    if (eventSource !== null) {
      eventSource.close();
      eventSource = null;
    }
  }

  function connect(tier) {
    disconnect();
    const url = `/api/stream?tier=${encodeURIComponent(String(tier))}`;
    const es = new EventSource(url);
    eventSource = es;

    es.addEventListener("snapshot", (ev) => {
      const payload = JSON.parse(ev.data);
      store.applySnapshot(payload);
    });

    es.addEventListener("tick", (ev) => {
      const tick = JSON.parse(ev.data);
      store.appendOrReplaceTick(tick);
    });

    es.addEventListener("status", (ev) => {
      const statusPayload = JSON.parse(ev.data);
      store.applyStatusEvent(statusPayload);
    });

    es.onerror = () => {
      const cur = store.getState();
      if (cur.mode === "live" && cur.sessionStatus === "LIVE") {
        store.applyStatusEvent({
          session_status: "STALE",
          reason: "SSE 连接中断，浏览器自动重连中...",
        });
      }
    };
  }

  return {
    connect,
    disconnect,
  };
}

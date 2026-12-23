export async function readEvents(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let end;
      while ((end = buffer.indexOf('\n\n')) !== -1) {
        const record = buffer.slice(0, end).split('\n');
        buffer = buffer.slice(end + 2);
        const name = record.find(line => line.startsWith('event: '))?.slice(7);
        const data = record.find(line => line.startsWith('data: '))?.slice(6);
        if (name && data) onEvent(name, JSON.parse(data));
      }
      if (done) break;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

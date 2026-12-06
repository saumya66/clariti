// Kept outside the app renderer so route changes cannot tear down capture.
export const recordingPage = `<!doctype html><meta charset="utf-8"><video muted autoplay></video><script>
let recorder, stream, id, queue = Promise.resolve(), partial = false;
const api = window.recordingWorker;
const video = document.querySelector('video');
async function emit(event) { return api.emit({ id, ...event }); }
function stop(isPartial) {
  partial = partial || isPartial;
  if (recorder && recorder.state !== 'inactive') recorder.stop();
}
api.onCommand(async command => {
  if (command.type === 'stop') { stop(command.partial); return; }
  if (command.type !== 'start') return;
  id = command.id;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: {
      mandatory: { chromeMediaSource: 'desktop', chromeMediaSourceId: command.sourceId,
        maxFrameRate: 20 }
    }});
    video.srcObject = stream;
    await video.play();
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('No video frames received')), 8000);
      video.requestVideoFrameCallback(() => { clearTimeout(timer); resolve(); });
    });
    const mimeType = ['video/webm;codecs=vp8', 'video/webm'].find(t => MediaRecorder.isTypeSupported(t));
    if (!mimeType) throw new Error('WebM recording is unavailable');
    recorder = new MediaRecorder(stream, { mimeType, videoBitsPerSecond: 1800000 });
    recorder.ondataavailable = event => {
      if (!event.data.size) return;
      queue = queue.then(async () => {
        const result = await emit({ type: 'chunk', data: await event.data.arrayBuffer() });
        if (result && result.stop) stop(true);
      }).catch(async () => { partial = true; stop(true); });
    };
    recorder.onstop = async () => {
      await queue;
      stream.getTracks().forEach(t => t.stop());
      video.srcObject = null;
      await emit({ type: 'finished', partial });
    };
    recorder.onerror = () => { partial = true; stop(true); };
    stream.getVideoTracks()[0].onended = () => stop(true);
    recorder.start(1000);
    const settings = stream.getVideoTracks()[0].getSettings();
    await emit({ type: 'started', startedAt: Date.now(), mimeType,
      width: settings.width, height: settings.height });
  } catch (error) {
    if (stream) stream.getTracks().forEach(t => t.stop());
    await emit({ type: 'failed', error: error.message || 'Could not record this window' });
  }
});
</script>`;

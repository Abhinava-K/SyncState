/**
 * Off-main-thread 32-bit float PCM microphone recorder using AudioWorkletNode,
 * with automatic fallback to ScriptProcessorNode on older runtimes.
 */

const WORKLET_SOURCE = `
class SyncStatePcmProcessor extends AudioWorkletProcessor {
  process(inputs) {
    const input = inputs[0];
    if (input && input[0] && input[0].length > 0) {
      // Copy channel 0 buffer before posting so ownership is deterministic
      const copy = new Float32Array(input[0]);
      this.port.postMessage(copy, [copy.buffer]);
    }
    return true;
  }
}
registerProcessor('syncstate-pcm-processor', SyncStatePcmProcessor);
`;

export interface PcmRecorderHandle {
  disconnect: () => void;
  mode: 'audioworklet' | 'scriptprocessor';
}

export async function createPcmAudioRecorder(
  audioCtx: AudioContext,
  sourceNode: MediaStreamAudioSourceNode,
  onChunk: (samples: Float32Array) => void,
): Promise<PcmRecorderHandle> {
  if (audioCtx.audioWorklet && typeof AudioWorkletNode !== 'undefined') {
    const blob = new Blob([WORKLET_SOURCE], { type: 'application/javascript' });
    const moduleUrl = URL.createObjectURL(blob);
    try {
      await audioCtx.audioWorklet.addModule(moduleUrl);
      const workletNode = new AudioWorkletNode(audioCtx, 'syncstate-pcm-processor', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        channelCount: 1,
      });
      workletNode.port.onmessage = (event: MessageEvent<Float32Array>) => {
        if (event.data && event.data.length > 0) {
          onChunk(event.data);
        }
      };
      // Connect to a silent gain node so the worklet clock keeps ticking without audio feedback
      const silentGain = audioCtx.createGain();
      silentGain.gain.value = 0;
      sourceNode.connect(workletNode);
      workletNode.connect(silentGain);
      silentGain.connect(audioCtx.destination);

      return {
        mode: 'audioworklet',
        disconnect: () => {
          try {
            workletNode.port.onmessage = null;
            workletNode.disconnect();
            silentGain.disconnect();
          } catch {
            // ignore disconnect errors during teardown
          }
        },
      };
    } catch {
      // Fall through to legacy ScriptProcessorNode below
    } finally {
      URL.revokeObjectURL(moduleUrl);
    }
  }

  // Fallback for environments without AudioWorklet support
  const processor = audioCtx.createScriptProcessor(4096, 1, 1);
  processor.onaudioprocess = (e) => {
    const inputData = e.inputBuffer.getChannelData(0);
    onChunk(new Float32Array(inputData));
  };
  const silentGain = audioCtx.createGain();
  silentGain.gain.value = 0;
  sourceNode.connect(processor);
  processor.connect(silentGain);
  silentGain.connect(audioCtx.destination);

  return {
    mode: 'scriptprocessor',
    disconnect: () => {
      try {
        processor.onaudioprocess = null;
        processor.disconnect();
        silentGain.disconnect();
      } catch {
        // ignore
      }
    },
  };
}

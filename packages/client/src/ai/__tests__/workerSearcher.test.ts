import type { WorkerReply, WorkerRequest } from '../worker';
import { PATIENCE, WorkerSearcher } from '../workerSearcher';
import type { WorkerPort } from '../workerSearcher';

const BUDGET = { rounds: 1, ms: 100 };

/** A worker that says only what the test makes it say. */
function fakeWorker() {
  const sent: WorkerRequest[] = [];
  const port: WorkerPort = {
    onmessage: null,
    onerror: null,
    postMessage: (request: WorkerRequest) => { sent.push(request); },
    terminate: jest.fn(),
  };
  const self = port as Worker;
  return {
    port,
    reply: (reply: WorkerReply) => port.onmessage?.call(self, { data: reply } as MessageEvent),
    crash: () => port.onerror?.call(self, { message: '' } as ErrorEvent),
    lastId: () => sent[sent.length - 1].id,
  };
}

describe('WorkerSearcher', () => {
  beforeEach(() => { jest.useFakeTimers(); });
  afterEach(() => { jest.useRealTimers(); });

  it('passes on the answer', async () => {
    const worker = fakeWorker();
    const running = new WorkerSearcher(worker.port).run(BUDGET);
    worker.reply({ id: worker.lastId(), ok: true, result: { visits: [3], rounds: 1 } });
    await expect(running).resolves.toEqual({ visits: [3], rounds: 1 });
  });

  it('refuses calls when the worker had already failed to start', async () => {
    const worker = fakeWorker();
    const searcher = new WorkerSearcher(worker.port);
    worker.crash();
    await expect(searcher.run(BUDGET)).rejects.toThrow('could not start');
  });

  it('gives up on a worker that stops answering', async () => {
    const worker = fakeWorker();
    const running = new WorkerSearcher(worker.port).run(BUDGET);
    const outcome = expect(running).rejects.toThrow('stopped answering');
    await jest.advanceTimersByTimeAsync(PATIENCE * 1000);
    await outcome;
    expect(worker.port.terminate).toHaveBeenCalled();
  });

  it('leaves a worker alone once it has answered', async () => {
    const worker = fakeWorker();
    const searcher = new WorkerSearcher(worker.port);
    const running = searcher.run(BUDGET);
    worker.reply({ id: worker.lastId(), ok: true, result: null });
    await running;
    await jest.advanceTimersByTimeAsync(PATIENCE * 2000);
    expect(worker.port.terminate).not.toHaveBeenCalled();
  });

  it('ends open calls when it is closed', async () => {
    const searcher = new WorkerSearcher(fakeWorker().port);
    const running = searcher.run(BUDGET);
    searcher.terminate();
    await expect(running).rejects.toThrow('closed');
  });
});

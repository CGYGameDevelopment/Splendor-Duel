import { readFileSync } from 'node:fs';
import path from 'node:path';
import { compareWithPython, readCases } from './parity';
import { readNetwork } from './readNetwork';

const BATCH = 16;

describe('the port of the network and its inputs', () => {
  it('agrees with Python on positions from real games', async () => {
    // Arrange
    const network = await readNetwork(path.join(__dirname, '../wasm'), BATCH);
    const cases = readCases(readFileSync(path.join(__dirname, 'parity.json.gz')));

    // Act
    const report = compareWithPython(network, cases, BATCH);

    // Assert: 16-bit weights cost a little precision, the inputs none.
    expect(report.positions).toBe(40);
    expect(report.inputMismatches).toBe(0);
    expect(report.probability).toBeLessThan(0.005);
    expect(report.value).toBeLessThan(0.005);
    expect(report.belief).toBeLessThan(0.01);
    expect(report.sameBestMove).toBe(report.positions);
  });

  it('judges a position the same whatever else is in the batch', async () => {
    const network = await readNetwork(path.join(__dirname, '../wasm'), BATCH);
    const cases = readCases(readFileSync(path.join(__dirname, 'parity.json.gz')));
    const judge = (batch: number) => compareWithPython(network, cases, batch);
    expect(judge(1)).toEqual(judge(BATCH));
  });
});

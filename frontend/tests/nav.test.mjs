import test from 'node:test'
import assert from 'node:assert/strict'
import { navGroupsFor } from '../src/utils/nav.js'

const labels = (groups, name) => groups.find((g) => g.label === name).items.map((i) => i.label)

test('Sports sits after Trading and holds Kalshi and Tennis', () => {
  const groups = navGroupsFor(true)
  assert.deepEqual(groups.map((g) => g.label), ['Trading', 'Sports', 'Research', 'Settings'])
  assert.deepEqual(labels(groups, 'Sports'), ['Kalshi', 'Tennis'])
  assert.equal(groups[1].items[1].to, '/tennis')
})

test('Tennis is left out while the server has it switched off', () => {
  assert.deepEqual(labels(navGroupsFor(false), 'Sports'), ['Kalshi'])
})

test('Kalshi and Tennis appear nowhere else', () => {
  const groups = navGroupsFor(true)
  for (const name of ['Trading', 'Research', 'Settings']) {
    const found = labels(groups, name).filter((l) => l === 'Kalshi' || l === 'Tennis')
    assert.deepEqual(found, [])
  }
})

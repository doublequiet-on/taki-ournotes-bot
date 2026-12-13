// Per-instance defaults have their own revisions, independent of catalog access.
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'

export type RankingRegion = 'jp' | 'tw' | 'kr' | 'en'
type Row = { group_id: string; region: RankingRegion | null; revision: number }

export class GroupRegions {
  private file: string
  private scope: string

  constructor(directory: string, identity: { appId: string; instanceId: string }) {
    this.file = join(directory, 'group-regions.v1.sqlite3')
    this.scope = JSON.stringify([identity.instanceId, identity.appId, 'qq'])
  }

  private read(id?: string): Row[] {
    if (!existsSync(this.file)) return []
    const db = new DatabaseSync(this.file, { readOnly: true })
    try {
      const select = 'SELECT group_id, region, revision FROM group_regions WHERE scope=?'
      return (id === undefined ? db.prepare(select).all(this.scope)
        : db.prepare(select + ' AND group_id=?').all(this.scope, id)) as Row[]
    } finally { db.close() }
  }

  get(id: string) { return this.read(id)[0]?.region ?? undefined }

  list() {
    return Object.fromEntries(this.read().map(row => [row.group_id, {region:row.region, revision:row.revision}]))
  }

  update(value: unknown) {
    const row = value as Row
    if (!row || Object.keys(row).sort().join() !== 'group_id,region,revision'
        || typeof row.group_id !== 'string' || !/^[A-Za-z0-9_-]{1,128}$/.test(row.group_id)
        || ![null,'jp','tw','kr','en'].includes(row.region)
        || !Number.isSafeInteger(row.revision) || row.revision < 0) throw Error('invalid_group_region')
    const db = new DatabaseSync(this.file)
    try {
      db.exec("CREATE TABLE IF NOT EXISTS group_regions (scope TEXT NOT NULL, group_id TEXT NOT NULL, region TEXT CHECK(region IN ('jp','tw','kr','en')), revision INTEGER NOT NULL, PRIMARY KEY(scope,group_id))")
      const result = row.revision === 0
        ? db.prepare('INSERT OR IGNORE INTO group_regions VALUES(?,?,?,1)').run(this.scope,row.group_id,row.region)
        : db.prepare('UPDATE group_regions SET region=?, revision=revision+1 WHERE scope=? AND group_id=? AND revision=?')
          .run(row.region,this.scope,row.group_id,row.revision)
      if (result.changes !== 1) throw Error('group_region_conflict')
      return {region:row.region, revision:row.revision+1}
    } finally { db.close() }
  }
}

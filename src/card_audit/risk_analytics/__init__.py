"""Risk analytics: 快闪型企业 (flash companies) and 三异企业 (three-anomaly companies).

Everything here is derived data. The tables can be rebuilt from the business database, the audit snapshots and the
enterprise cache at any time; nothing in this package writes to those sources, and nothing calls Qichacha unless an
administrator starts an enrichment job."""

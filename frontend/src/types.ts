export interface RouterInfo {
  id: string;
  name: string;
  host: string;
  api_port: number;
  use_tls: boolean;
  tls_verify: boolean;
  transport: string;
  username: string;
  has_password: boolean;
  enabled: boolean;
  poll_interval_s: number;
  import_interfaces: string[];
  create_interface: string | null;
  pool_name: string | null;
  peer_dns: string[];
  public_endpoint: string | null;
  peer_allowed_ips: string[];
  peer_keepalive_s: number;
  psk_enabled: boolean;
  online_threshold_s: number;
  status: "ok" | "error" | "unknown";
  last_sync_at: string | null;
  last_error: string | null;
  router_version: string | null;
  identity: string | null;
  peers_total: number;
  peers_online: number;
  created_at: string;
  updated_at: string;
}

export interface PeerInfo {
  id: string;
  router_id: string;
  interface: string;
  name: string | null;
  public_key: string;
  comment: string | null;
  owner: string | null;
  allowed_address: string | null;
  allowed_address_raw: string | null;
  source: "managed" | "imported";
  desired_state: "active" | "disabled" | "revoked";
  observed_state: "active" | "disabled" | "missing" | "revoked";
  status: "online" | "offline" | "disabled" | "missing" | "revoked" | "pending" | "conflict";
  online: boolean;
  last_handshake_at: string | null;
  last_handshake_age_s: number | null;
  rx_bytes: number;
  tx_bytes: number;
  rx_bps: number;
  tx_bps: number;
  total_rx_bytes: number;
  total_tx_bytes: number;
  last_seen_at: string | null;
  created_at: string;
  updated_at: string;
  revoked_at: string | null;
}

export interface PeerCreateResult {
  peer: PeerInfo;
  config: string;
  qr: string;
}

export interface AllowedIpsPreset {
  id: string;
  title: string;
  description: string;
  group: string | null;
  all_traffic: boolean;
}

export interface AllowedIpsPresetData {
  id: string;
  title: string;
  description: string;
  all_traffic: boolean;
  cidrs: string[];
  stale: boolean;
  source: string;
}

export interface WgInterface {
  id?: string;
  name: string;
  mtu: number;
  listen_port: number;
  public_key: string;
  running?: boolean;
  disabled?: boolean;
}

export interface PoolInfo {
  id?: string;
  name: string;
  ranges_raw: string;
  ranges: [string, string][];
  total?: number | null;
  used?: number | null;
  available?: number | null;
}

export interface TestConnectionResult {
  ok: boolean;
  error: string | null;
  version?: string;
  identity?: string;
  board?: string;
  interfaces?: WgInterface[];
  pools?: PoolInfo[];
  addresses?: { address: string; interface: string }[];
}

export interface SeriesPoint {
  t: number;
  ts: string;
  rx_bps: number;
  tx_bps: number;
  online: boolean;
}

export interface PeerStats {
  range: string;
  granularity: string;
  points: SeriesPoint[];
  total_rx_bytes: number;
  total_tx_bytes: number;
}

export interface OverviewData {
  range: string;
  online_now: number;
  total_peers: number;
  total_rx_bytes: number;
  total_tx_bytes: number;
  series: { t: number; ts: string; rx_bps: number; tx_bps: number; online: number }[];
  top_peers: {
    id: string;
    name: string | null;
    comment: string | null;
    owner: string | null;
    allowed_address: string | null;
    online: boolean;
    rx_bps: number;
    tx_bps: number;
    total_rx_bytes: number;
    total_tx_bytes: number;
  }[];
}

export interface AuditEntry {
  id: number;
  ts: string;
  actor: string;
  action: string;
  router_id: string | null;
  peer_id: string | null;
  details: Record<string, unknown>;
}

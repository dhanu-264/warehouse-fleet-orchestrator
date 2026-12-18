export type Cell = [number, number];

export type RobotStatus =
  | "IDLE" | "BIDDING" | "ASSIGNED" | "MOVING"
  | "PICKING" | "DELIVERING" | "CHARGING" | "FAILED";

export interface Robot {
  id: string;
  position: Cell;
  battery: number;
  payload: number;
  payload_capacity: number;
  payload_utilization: number;
  status: RobotStatus;
  current_task: string | null;
  path: Cell[];
  queue: string[];
  phase: string;
}

export type TaskStatus = "PENDING" | "ASSIGNED" | "IN_PROGRESS" | "DONE" | "FAILED" | "CANCELLED";

export interface Task {
  id: string;
  mission_id: string;
  pickup: Cell;
  dropoff: Cell;
  zone: string | null;
  weight: number;
  priority: number;
  depends_on: string[];
  status: TaskStatus;
  assigned_to: string | null;
  created_tick: number;
  completed_tick: number | null;
}

export interface Mission {
  id: string;
  command: string;
  status: "PLANNED" | "RUNNING" | "COMPLETED" | "FAILED";
  task_ids: string[];
  summary: string;
  source: string;
}

export interface AgentEvent {
  tick: number;
  agent: string;
  kind: string;
  message: string;
  data: Record<string, unknown>;
}

export interface Metrics {
  mode: "proposed" | "baseline";
  tick: number;
  tasks_total: number;
  tasks_completed: number;
  tasks_pending: number;
  avg_completion_time: number;
  throughput_per_100_ticks: number;
  fleet_utilization: number;
  robot_utilization: Record<string, number>;
  collision_count: number;
  deadlock_count: number;
  blocked_move_attempts: number;
  replans: number;
  replanning_latency_ms: number;
  replanning_latency_p95_ms: number;
  plan_failures: number;
  recovery_actions: number;
  failure_recovery_time: number;
  reauctions: number;
  auctions: number;
  missions: Record<string, { status: string; done: number; total: number }>;
}

export interface DemoState {
  active: boolean;
  finished: boolean;
  step: number;
  total: number;
  message: string;
}

export interface Telemetry {
  type: "telemetry";
  tick: number;
  running: boolean;
  speed: number;
  mode: "proposed" | "baseline";
  demo: DemoState;
  robots: Robot[];
  obstacles: Cell[];
  tasks: Task[];
  missions: Mission[];
  events: AgentEvent[];
  metrics: Metrics;
}

export interface WarehouseMap {
  width: number;
  height: number;
  shelves: Cell[];
  walls: Cell[];
  pickups: Cell[];
  deliveries: Record<string, Cell[]>;
  chargers: Cell[];
  obstacles: Cell[];
}

"use client";

import { useMemo, useState } from "react";
import { useEngineers, useEngineersPaged, useWards, useAdminUsers, useCreateEngineerMutation, useMe } from "@/queries/index";
import { Card, CardContent } from "@/components/ui/card";
import { QueryError } from "@/components/shared/query-error";
import { SortHeaders } from "@/components/shared/sort-headers";
import { ListPager } from "@/components/shared/list-pager";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Progress } from "@/components/ui/progress";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { toast } from "sonner";
import {
  Clock,
  Construction,
  HardHat,
  Layers,
  MapPin,
  Plus,
  Search,
  Trash2,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { humanize } from "@/lib/format";

// Mirror the model taxonomy (pothole / garbage / debris) plus the general
// fallback. Retired database categories are gone from the model, so they must
// not be offered here.
const SPEC_ICONS: Record<string, LucideIcon> = {
  road_maintenance: Construction,
  garbage_collection: Trash2,
  debris_removal: Layers,
  general: Wrench,
};

const SPECIALIZATIONS = [
  "general",
  "road_maintenance",
  "garbage_collection",
  "debris_removal",
];

function workloadColor(pct: number) {
  if (pct > 80) return "bg-red-500";
  if (pct > 50) return "bg-amber-500";
  return "bg-emerald-500";
}

export default function EngineersPage() {
  const { data: currentUser } = useMe();
  const isAdmin =
    currentUser?.role === "admin" || currentUser?.role === "super_admin";
  const createMutation = useCreateEngineerMutation();
  const { data: wards } = useWards();

  // Server-side filter/sort/pagination state. The roster can grow past one
  // page, so the list pages over the table rather than slicing a fetch.
  const [search, setSearch] = useState("");
  const [specFilter, setSpecFilter] = useState<string>("all");
  const [availability, setAvailability] = useState<string>("all");
  const [sort, setSort] = useState("current_workload");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(1);
  const PAGE_SIZE = 12;

  const queryParams = useMemo(
    () => ({
      skip: (page - 1) * PAGE_SIZE,
      limit: PAGE_SIZE,
      specialization: specFilter !== "all" ? specFilter : undefined,
      available: availability === "all" ? undefined : availability === "available",
      sort,
      order,
    }),
    [page, specFilter, availability, sort, order]
  );

  const { data, isLoading, isError, error, refetch, isFetching } = useEngineersPaged(queryParams);
  // Summary cards read the unpaginated roster so their counts reflect the whole
  // team, not just the visible page.
  const { data: allEngineers } = useEngineers();

  const [dialogOpen, setDialogOpen] = useState(false);
  const [selectedUserId, setSelectedUserId] = useState<string>("");
  const [selectedWardId, setSelectedWardId] = useState<string>("");
  const [specialization, setSpecialization] = useState("general");
  const [maxWorkload, setMaxWorkload] = useState("10");

  const wardName = (id: number) =>
    wards?.find((w) => w.id === id)?.name ?? `Ward ${id}`;

  const list = useMemo(() => data?.items ?? [], [data]);
  const total = data?.total ?? 0;

  // Client-side search narrows the visible slice by specialization or ward
  // name without a round trip; the server already handled the specialization
  // and availability filters, so this only refines what is already paged in.
  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter((e) => {
      const ward = wards?.find((w) => w.id === e.ward_id)?.name ?? "";
      return (
        e.specialization.toLowerCase().includes(q) ||
        ward.toLowerCase().includes(q)
      );
    });
  }, [list, search, wards]);

  const roster = allEngineers ?? list;
  const available = roster.filter((e) => e.is_available).length;
  const busy = roster.length - available;
  const avgResolution =
    roster.length > 0
      ? roster.reduce((sum, e) => sum + e.avg_resolution_hours, 0) / roster.length
      : 0;

  const engineerUserIds = new Set(roster.map((e) => e.user_id));

  const summary = [
    { label: "Engineers", value: roster.length, icon: HardHat, chip: "bg-blue-50 text-blue-600 dark:bg-blue-400/10 dark:text-blue-300" },
    { label: "Available", value: available, icon: Wrench, chip: "bg-emerald-50 text-emerald-600 dark:bg-emerald-400/10 dark:text-emerald-300" },
    { label: "On assignment", value: busy, icon: Clock, chip: "bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300" },
    {
      label: "Avg resolution",
      value: avgResolution ? `${avgResolution.toFixed(1)}h` : "—",
      icon: Clock,
      chip: "bg-teal-50 text-teal-600 dark:bg-teal-400/10 dark:text-teal-300",
    },
  ];

  const handleCreate = async () => {
    if (!selectedUserId || !selectedWardId) {
      toast.error("Select a user and ward");
      return;
    }
    try {
      await createMutation.mutateAsync({
        user_id: Number(selectedUserId),
        ward_id: Number(selectedWardId),
        specialization,
        max_workload: Number(maxWorkload),
      });
      toast.success("Engineer added");
      setDialogOpen(false);
      setSelectedUserId("");
      setSelectedWardId("");
      setSpecialization("general");
      setMaxWorkload("10");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to add engineer");
    }
  };

  return (
    <div className="space-y-6">
      {/* Summary */}
      <div className="flex items-center justify-between">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4 flex-1">
          {summary.map(({ label, value, icon: Icon, chip }) => (
            <Card key={label}>
              <CardContent className="flex items-center justify-between p-5">
                <div>
                  <p className="text-sm font-medium text-muted-foreground">{label}</p>
                  <p className="mt-1.5 text-3xl font-semibold tracking-tight">{value}</p>
                </div>
                <div className={`flex h-11 w-11 items-center justify-center rounded-xl ${chip}`}>
                  <Icon className="h-5 w-5" />
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
        {isAdmin && (
          <Button className="ml-4 gap-2 shrink-0" onClick={() => setDialogOpen(true)}>
            <Plus className="h-4 w-4" />
            Add Engineer
          </Button>
        )}
      </div>

      {/* Toolbar: search, filters, sort */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 sm:w-64 sm:flex-none">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Search engineers…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-9"
          />
        </div>

        <Select value={specFilter} onValueChange={(v) => { setSpecFilter(v); setPage(1); }}>
          <SelectTrigger className="w-[180px]" aria-label="Specialization filter">
            <SelectValue placeholder="All specializations" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All specializations</SelectItem>
            {SPECIALIZATIONS.map((s) => (
              <SelectItem key={s} value={s}>
                {humanize(s)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={availability} onValueChange={(v) => { setAvailability(v); setPage(1); }}>
          <SelectTrigger className="w-[160px]" aria-label="Availability filter">
            <SelectValue placeholder="All statuses" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All engineers</SelectItem>
            <SelectItem value="available">Available only</SelectItem>
            <SelectItem value="busy">On assignment</SelectItem>
          </SelectContent>
        </Select>

        <SortHeaders
          className="ml-auto"
          sort={sort}
          order={order}
          onChange={(s, o) => { setSort(s); setOrder(o); setPage(1); }}
          options={[
            { key: "current_workload", label: "Workload" },
            { key: "avg_resolution_hours", label: "Avg resolution" },
            { key: "max_workload", label: "Capacity" },
          ]}
        />
      </div>

      {/* Cards */}
      {isError ? (
        <QueryError error={error} onRetry={() => refetch()} title="Could not load engineers" />
      ) : isLoading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-56 rounded-xl" />
          ))}
        </div>
      ) : visible.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center justify-center py-16 text-center">
            <div className="flex h-14 w-14 items-center justify-center rounded-full bg-muted">
              <HardHat className="h-7 w-7 text-muted-foreground" />
            </div>
            <h3 className="mt-4 text-base font-semibold">
              {total === 0 ? "No engineers registered yet" : "No engineers match your filters"}
            </h3>
            <p className="mt-1 max-w-sm text-sm text-muted-foreground">
              {total === 0
                ? isAdmin
                  ? "Click 'Add Engineer' to register the first field engineer."
                  : "Engineers will appear here once added by an admin."
                : "Try adjusting your search or clearing the active filters."}
            </p>
          </CardContent>
        </Card>
      ) : (
        <>
          <div className={`grid grid-cols-1 gap-4 transition-opacity md:grid-cols-2 lg:grid-cols-3 ${isFetching ? "opacity-60" : ""}`}>
            {visible.map((eng) => {
            const workloadPct =
              eng.max_workload > 0
                ? Math.min((eng.current_workload / eng.max_workload) * 100, 100)
                : 0;
            const SpecIcon = SPEC_ICONS[eng.specialization] ?? Wrench;
            const initials = humanize(eng.specialization ?? "General")
              .split(" ")
              .map((w) => w[0])
              .slice(0, 2)
              .join("")
              .toUpperCase();

            return (
              <Card key={eng.id} className="transition-all hover:-translate-y-0.5 hover:shadow-md">
                <CardContent className="space-y-4 p-5">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <Avatar size="lg">
                        <AvatarFallback className="bg-primary/10 text-primary">
                          {initials || "EN"}
                        </AvatarFallback>
                      </Avatar>
                      <div>
                        <p className="text-sm font-semibold">
                          {humanize(eng.specialization ?? "General")}
                        </p>
                        <p className="text-xs text-muted-foreground">Team member #{eng.id}</p>
                      </div>
                    </div>
                    <Badge
                      variant="secondary"
                      className={
                        eng.is_available
                          ? "border-transparent bg-emerald-50 text-emerald-700 dark:bg-emerald-400/10 dark:text-emerald-300"
                          : "border-transparent bg-muted text-muted-foreground"
                      }
                    >
                      <span
                        className={`mr-1.5 inline-block h-1.5 w-1.5 rounded-full ${
                          eng.is_available ? "bg-emerald-500" : "bg-slate-400"
                        }`}
                      />
                      {eng.is_available ? "Available" : "On assignment"}
                    </Badge>
                  </div>

                  <div className="flex items-center gap-2 rounded-lg bg-muted/50 px-3 py-2 text-sm">
                    <SpecIcon className="h-4 w-4 text-muted-foreground" />
                    <span className="text-muted-foreground">Specialization</span>
                    <span className="ml-auto font-medium">
                      {humanize(eng.specialization ?? "General")}
                    </span>
                  </div>

                  <div className="flex items-center gap-2 text-sm">
                    <MapPin className="h-4 w-4 text-muted-foreground" />
                    <span className="text-muted-foreground">Zone</span>
                    <span className="ml-auto font-medium">{wardName(eng.ward_id)}</span>
                  </div>

                  <div className="space-y-2">
                    <div className="flex justify-between text-sm">
                      <span className="text-muted-foreground">Workload</span>
                      <span className="font-medium">
                        {eng.current_workload}/{eng.max_workload} issues
                      </span>
                    </div>
                    <Progress
                      value={workloadPct}
                      indicatorClassName={workloadColor(workloadPct)}
                      aria-label={`Workload for engineer ${eng.user_id}`}
                    />
                  </div>

                  <div className="flex items-center justify-between border-t pt-3 text-xs text-muted-foreground">
                    <span className="inline-flex items-center gap-1.5">
                      <Clock className="h-3.5 w-3.5" />
                      Avg resolution
                    </span>
                    <span className="font-medium text-foreground">
                      {eng.avg_resolution_hours.toFixed(1)} hours
                    </span>
                  </div>
                </CardContent>
              </Card>
            );
          })}
          </div>
          <ListPager page={page} total={total} pageSize={PAGE_SIZE} onPageChange={setPage} />
        </>
      )}

      {/* Add Engineer Dialog */}
      <AddEngineerDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        selectedUserId={selectedUserId}
        setSelectedUserId={setSelectedUserId}
        selectedWardId={selectedWardId}
        setSelectedWardId={setSelectedWardId}
        specialization={specialization}
        setSpecialization={setSpecialization}
        maxWorkload={maxWorkload}
        setMaxWorkload={setMaxWorkload}
        onSubmit={handleCreate}
        engineerUserIds={engineerUserIds}
        wards={wards ?? []}
      />
    </div>
  );
}

function AddEngineerDialog({
  open,
  onOpenChange,
  selectedUserId,
  setSelectedUserId,
  selectedWardId,
  setSelectedWardId,
  specialization,
  setSpecialization,
  maxWorkload,
  setMaxWorkload,
  onSubmit,
  engineerUserIds,
  wards,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  selectedUserId: string;
  setSelectedUserId: (v: string) => void;
  selectedWardId: string;
  setSelectedWardId: (v: string) => void;
  specialization: string;
  setSpecialization: (v: string) => void;
  maxWorkload: string;
  setMaxWorkload: (v: string) => void;
  onSubmit: () => void;
  engineerUserIds: Set<number>;
  wards: Array<{ id: number; name: string }>;
}) {
  // The dialog stays mounted so its open/close transition can animate. Fetch
  // the admin-only user list only once it is actually opened (admins only), so
  // field workers do not get a 403 in the console on every engineers page load.
  const { data: usersData } = useAdminUsers({ limit: 100 }, { enabled: open });
  const users = (usersData?.items ?? []).filter(
    (u) => u.role !== "admin" && !engineerUserIds.has(u.id)
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Add Engineer</DialogTitle>
          <DialogDescription>
            Assign an existing user as a field engineer. They will be promoted to the engineer role.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4 py-2">
          <div className="space-y-1.5">
            <label className="text-sm font-medium">User</label>
            <Select value={selectedUserId} onValueChange={setSelectedUserId}>
              <SelectTrigger className="h-9 text-sm" aria-label="User">
                <SelectValue placeholder="Select a user..." />
              </SelectTrigger>
              <SelectContent>
                {users.length === 0 && (
                  <SelectItem value="none" disabled className="text-sm">
                    No eligible users
                  </SelectItem>
                )}
                {users.map((u) => (
                  <SelectItem key={u.id} value={String(u.id)} className="text-sm">
                    {u.full_name} ({u.email})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label className="text-sm font-medium">Ward</label>
            <Select value={selectedWardId} onValueChange={setSelectedWardId}>
              <SelectTrigger className="h-9 text-sm" aria-label="Ward">
                <SelectValue placeholder="Select a ward..." />
              </SelectTrigger>
              <SelectContent>
                {wards.map((w) => (
                  <SelectItem key={w.id} value={String(w.id)} className="text-sm">
                    {w.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label className="text-sm font-medium">Specialization</label>
            <Select value={specialization} onValueChange={setSpecialization}>
              <SelectTrigger className="h-9 text-sm" aria-label="Specialization">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SPECIALIZATIONS.map((s) => (
                  <SelectItem key={s} value={s} className="text-sm">
                    {humanize(s)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <label className="text-sm font-medium">Max workload</label>
            <Input
              type="number"
              min={1}
              max={50}
              value={maxWorkload}
              onChange={(e) => setMaxWorkload(e.target.value)}
              className="h-9 text-sm"
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={onSubmit} disabled={!selectedUserId || !selectedWardId}>
            Add Engineer
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

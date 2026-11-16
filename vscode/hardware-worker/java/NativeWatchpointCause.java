/* Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 * Used only by the exact-device, reviewed native-class transformations.
 */
package pp.mplab;

import java.lang.ref.WeakReference;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.WeakHashMap;

public final class NativeWatchpointCause {
    private record Point(Object uuid, long address, int function, WeakReference<Object> reference) {}
    private static final class Frame {
        final long cycle;
        final Point[] slots = new Point[2];
        final long[] comparators = new long[2], functions = new long[2];
        volatile List<Point> hits = List.of();
        volatile boolean armed;
        long dfsr;
        Frame(long cycle) { this.cycle = cycle; }
    }
    private static final Map<Object, Frame> FRAMES = new WeakHashMap<>();
    private static final Map<Object, Map<Object, Long>> IDS = new WeakHashMap<>();
    private static final List<String> TRACE = new ArrayList<>();
    private static long sequence;

    private static Object field(Object value, String name) throws Exception {
        for (Class<?> type = value.getClass(); type != null; type = type.getSuperclass()) {
            try { var f = type.getDeclaredField(name); f.setAccessible(true); return f.get(value); }
            catch (NoSuchFieldException absent) { /* Search the reviewed superclass. */ }
        }
        throw new NoSuchFieldException(name);
    }
    private static Method method(Object value, String name, int count) throws Exception {
        for (Method m : value.getClass().getMethods()) if (m.getName().equals(name) && m.getParameterCount() == count) { m.setAccessible(true); return m; }
        throw new NoSuchMethodException(name);
    }
    private static Object call(Object value, String name) throws Exception { return method(value, name, 0).invoke(value); }
    private static long read(Object controller, long address) throws Exception {
        Method m = method(controller, "DebugReadTargetMemory", 4);
        Object memory = m.getParameterTypes()[0].getField("Emulation").get(null);
        byte[] bytes = new byte[4];
        if (!Boolean.TRUE.equals(m.invoke(controller, memory, address, address + 3L, bytes))) throw new IllegalStateException("Native debug-status read rejected at 0x" + Long.toHexString(address));
        return Integer.toUnsignedLong(ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).getInt());
    }
    private static void clear(Object controller) throws Exception {
        Method m = method(controller, "DebugWriteTargetMemory", 4);
        Object memory = m.getParameterTypes()[0].getField("Emulation").get(null);
        if (!Boolean.TRUE.equals(m.invoke(controller, memory, 0xe000ed30L, 0xe000ed33L, new byte[]{31, 0, 0, 0}))) throw new IllegalStateException("Native DFSR clear rejected");
        if ((read(controller, 0xe000ed30L) & 31L) != 0) throw new IllegalStateException("Native DFSR did not clear before run");
    }
    private static List<Point> points(Object handler) throws Exception {
        Object cph = field(handler, "CPHndlr");
        Method m = method(cph, "GetBPsInfo", 3);
        Object all = m.getParameterTypes()[0].getField("All").get(null);
        Collection<?> points = (Collection<?>)m.invoke(cph, all, Long.MAX_VALUE, null);
        List<Point> result = new ArrayList<>();
        if (points != null) for (Object cp : points) {
            if (!Boolean.TRUE.equals(call(cp, "getEnabled")) || !"DATA".equals(call(cp, "getBreakType").toString()) || Boolean.TRUE.equals(call(cp, "getIsSoftwareBreakpoint"))) continue;
            int function = switch (call(cp, "getAccessType").toString()) { case "READ" -> 5; case "WRITE" -> 6; case "EITHER" -> 7; default -> throw new IllegalStateException("Unknown data watch access type"); };
            Object uuid = call(cp, "getUUID");
            if (uuid == null) throw new IllegalStateException("Native watch has no stable control-point UUID");
            result.add(new Point(uuid, ((Number)call(cp, "getBreakAddress")).longValue(), function, new WeakReference<>(cp)));
        }
        return result;
    }
    public static void beforeRun(Object handler) {
        Frame frame;
        synchronized (FRAMES) { FRAMES.remove(handler); frame = new Frame(++sequence); }
        try {
            List<Point> points = points(handler);
            if (points.isEmpty()) return; // Ordinary code/step debugging adds no controller operations.
            Object controller = field(handler, "DebugInt");
            if ((read(controller, 0xe000edf0L) & (1L << 17)) == 0) throw new IllegalStateException("Native watch arming requires a halted core");
            if ((read(controller, 0xe0001000L) >>> 28) != 2) throw new IllegalStateException("Unreviewed native DWT comparator count");
            List<Object> mapped = new ArrayList<>();
            for (int slot = 0; slot < 2; slot++) {
                long base = 0xe0001020L + 16L * slot;
                long address = read(controller, base), mask = read(controller, base + 4), function = read(controller, base + 8) & 15;
                frame.comparators[slot] = address; frame.functions[slot] = function;
                if (function == 0) continue;
                // The reviewed controller retires an unused comparator with
                // COMP=0xFFFFFFFF while retaining its previous FUNCTION value.
                // It has no active control-point correspondence. MATCHED was
                // still consumed above; a fresh unexpected match cannot be
                // attributed to a different live watch in afterHalt().
                if (address == 0xffffffffL && mask == 0) continue;
                if (mask != 0 || function < 5 || function > 7) throw new IllegalStateException("Unreviewed native DWT function/mask");
                Point candidate = null;
                for (Point point : points) if (point.address == address && point.function == function) {
                    if (candidate != null) throw new IllegalStateException("Ambiguous native comparator/control-point correspondence");
                    candidate = point;
                }
                if (candidate == null || mapped.contains(candidate.uuid)) throw new IllegalStateException("Programmed native comparator has no unique data control point");
                frame.slots[slot] = candidate; mapped.add(candidate.uuid);
            }
            if (mapped.size() != points.size()) throw new IllegalStateException("Not every native data watch has a programmed comparator");
            clear(controller);
            frame.armed = true;
            synchronized (FRAMES) { FRAMES.put(handler, frame); }
            trace(frame, "armed", null);
        } catch (Exception failure) { trace(frame, "arm-error", failure); throw new IllegalStateException("Cannot establish fresh native watchpoint cause", failure); }
    }
    public static void afterHalt(Object handler) {
        Frame frame;
        synchronized (FRAMES) { frame = FRAMES.get(handler); }
        if (frame == null || !frame.armed) return;
        frame.armed = false;
        frame.hits = List.of();
        List<Point> hits = new ArrayList<>();
        try {
            Object controller = field(handler, "DebugInt");
            if ((read(controller, 0xe000edf0L) & (1L << 17)) == 0) throw new IllegalStateException("Native halt capture did not observe a halted core");
            frame.dfsr = read(controller, 0xe000ed30L);
            for (int slot = 0; slot < 2; slot++) {
                long function = read(controller, 0xe0001028L + 16L * slot);
                frame.functions[slot] = function;
                if ((frame.dfsr & 4) == 0 || (function & (1L << 24)) == 0) continue;
                Point point = frame.slots[slot];
                if (point == null || (function & 15) != point.function || point.reference.get() == null) throw new IllegalStateException("Matched native comparator lost its established correspondence");
                hits.add(point);
            }
            if ((frame.dfsr & 4) != 0 && hits.isEmpty()) throw new IllegalStateException("Fresh native DWT event has no matched reviewed comparator");
            frame.hits = List.copyOf(hits);
            trace(frame, "halt", null);
        } catch (Exception failure) { frame.hits = List.of(); trace(frame, "capture-error", failure); }
    }
    public static Object firstCause(Object handler) {
        synchronized (FRAMES) {
            Frame frame = FRAMES.get(handler);
            return frame == null || frame.hits.isEmpty() ? null : frame.hits.get(0).reference.get();
        }
    }
    public static void registerData(Object adapter, Object cp, Object bp, Object context) {
        if (cp == null || bp == null || context == null) return;
        try {
            Object uuid = call(cp, "getUUID"), id = field(bp, "id");
            if (uuid == null || !(id instanceof Number)) return;
            synchronized (IDS) { IDS.computeIfAbsent(adapter, ignored -> new LinkedHashMap<>()).put(uuid, ((Number)id).longValue()); }
        } catch (Exception failure) { throw new IllegalStateException("Cannot register native data breakpoint identity", failure); }
    }
    public static void unregisterData(Object adapter, Object bp) {
        if (bp == null) return;
        try {
            Object id = field(bp, "id");
            synchronized (IDS) { Map<Object, Long> ids = IDS.get(adapter); if (ids != null && id instanceof Number) ids.values().removeIf(v -> v.longValue() == ((Number)id).longValue()); }
        } catch (Exception failure) { throw new IllegalStateException("Cannot unregister native data breakpoint identity", failure); }
    }
    public static List<Integer> dataIds(Object adapter, Object cause) {
        try {
            Object uuid = call(cause, "getUUID");
            List<Object> causes = new ArrayList<>(); causes.add(uuid);
            synchronized (FRAMES) {
                Frame matched = null;
                for (Frame frame : FRAMES.values()) if (frame.hits.stream().anyMatch(p -> p.uuid.equals(uuid))) {
                    if (matched != null) throw new IllegalStateException("Control-point UUID is ambiguous across native runs");
                    matched = frame;
                }
                if (matched != null) { causes.clear(); for (Point hit : matched.hits) causes.add(hit.uuid); }
            }
            List<Integer> result = new ArrayList<>();
            synchronized (IDS) { Map<Object, Long> ids = IDS.get(adapter); if (ids != null) for (Object cp : causes) {
                Long id = ids.get(cp);
                if (id != null) {
                    if (id < Integer.MIN_VALUE || id > Integer.MAX_VALUE) throw new IllegalStateException("Native DAP breakpoint ID is outside its integer range");
                    Integer value = id.intValue(); if (!result.contains(value)) result.add(value);
                }
            } }
            return result;
        } catch (Exception failure) { throw new IllegalStateException("Cannot resolve actual native data breakpoint identity", failure); }
    }
    private static synchronized void trace(Frame frame, String phase, Exception failure) {
        if (!"1".equals(System.getenv("PP_HARDWARE_BACKEND_TRACE"))) return;
        String receipt = System.getenv("PP_MPLAB_BP_FIX_RECEIPT"); if (receipt == null) return;
        try {
            StringBuilder slots = new StringBuilder(), hits = new StringBuilder();
            for (int n = 0; n < 2; n++) {
                if (n != 0) slots.append(','); Point p = frame.slots[n];
                slots.append("{\"slot\":").append(n).append(",\"address\":").append(frame.comparators[n]).append(",\"function\":").append(frame.functions[n]).append(",\"uuid\":").append(p == null ? "null" : quote(p.uuid.toString())).append('}');
            }
            for (Point p : frame.hits) { if (hits.length() != 0) hits.append(','); hits.append(quote(p.uuid.toString())); }
            TRACE.add("{\"cycle\":" + frame.cycle + ",\"at_ms\":" + System.currentTimeMillis() + ",\"phase\":" + quote(phase) + ",\"dfsr\":" + frame.dfsr + ",\"slots\":[" + slots + "],\"hits\":[" + hits + "],\"error\":" + (failure == null ? "null" : quote(failure.toString())) + "}");
            if (TRACE.size() > 128) TRACE.remove(0);
            Files.writeString(Path.of(receipt).getParent().resolve("pp-watchpoint-cause.json"), "{\"pid\":" + ProcessHandle.current().pid() + ",\"events\":[" + String.join(",", TRACE) + "]}");
        } catch (Exception ignored) { /* Diagnostics never assign or change a target cause. */ }
    }
    private static String quote(String text) { return "\"" + text.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r") + "\""; }
}

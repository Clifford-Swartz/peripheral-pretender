/* Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 * Correct reviewed vendor classes only in PP's isolated, exact-device JVM.
 * No vendor installation files or fuse/lock settings are changed.
 */
package pp.mplab;

import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.ProtectionDomain;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Timer;
import java.util.TimerTask;
import jdk.internal.org.objectweb.asm.*;

public final class InstructionBreakpointFix {
    private static final String OWNER = "com/microchip/mplab/backend/mdbcore/debugger/Debugger";
    private static final String BP = "com/microchip/mdb/debugadapter/protocol/types/Breakpoint";
    private static final String REVIEWED = "ae4a977a95d0eeb105b1e6bdd4a508d39311ec43dfc86f9fa20bab3d63e2a883";
    private static final String DATA = "com/microchip/mplab/backend/mdbcore/handlers/SetDataBreakpointsRequestHandler";
    private static final String SUBPROGRAM = "com/microchip/mplab/mdbcore/program/SubProgramInfo";
    private static final String RANGES = "com/microchip/mplab/mdbcore/objectfileparsing/section/DwarfArangesSection";
    private static final String LINES = "com/microchip/mplab/mdbcore/objectfileparsing/dwarf/DwarfStateMachine";
    private static final String RUNLOOP = "com/microchip/mplab/mdbcore/RI4Tool/RunLoopHandler";
    private static final String CORE = "com/microchip/mplab/mdbcore/debugger/MCDebugger";
    private static final String STATE = CORE + "$STATE";
    private static final String HANDLER = "com/microchip/mplab/mdbcore/RI4Tool/DebugHandler";
    private static final String ADAPTER = "com/microchip/mplab/backend/mdbcore/da/DebugAdapterDebugger";
    private static final String CAUSE = "pp/mplab/NativeWatchpointCause";
    private static final String CP = "com/microchip/mplab/mdbcore/ControlPointMediator/ControlPoint";
    private static final Map<String, String> HASHES = Map.of(OWNER, REVIEWED,
        DATA, "edc2cf48873463caac49533a45d15af8a412087bcdedaeb8ec78ef27436281ab",
        SUBPROGRAM, "080d05e6ea50243762a121293333e4cb071072c601e4c4b587d6ded8f08a672b",
        RANGES, "34aca3cf60bfb65ee6b7a4806970b9d580ff3627e6324bb897c6530e22ef0a13",
        LINES, "450a2ddaab32ce1f5c510c298e1b902d17a4bbe47430f81c9a7d9de03eaa6b9c",
        RUNLOOP, "6322b5ba163e946447813189cec8e58b50c4ed1b81f1a984ec442e66b770d740",
        CORE, "6be655c7e1e6cac51ba26d705f83d0a7b959bd6aabecf4c628a1e1564d8bcf72",
        HANDLER, "9e202d7f20e9abb63e9041ed785e7360ed203627382ee3c6c747ff4ef896f67b",
        ADAPTER, "72ea4ed536a9725f535973b4e91112b29923b69cd15e5025fd31714cec995529");
    private static final Map<String, String> RECEIPTS = new LinkedHashMap<>();
    private static boolean rejected;
    private static synchronized void receipt(String name, String status, String hash) {
        try {
            rejected |= !status.equals("applied");
            RECEIPTS.put(name, "{\"status\":\"" + status + "\",\"sha256\":\"" + hash + "\"}");
            StringBuilder classes = new StringBuilder();
            for (Map.Entry<String, String> entry : RECEIPTS.entrySet()) {
                if (classes.length() != 0) classes.append(',');
                classes.append('"').append(entry.getKey()).append("\":").append(entry.getValue());
            }
            String file = System.getenv("PP_MPLAB_BP_FIX_RECEIPT");
            if (file != null) Files.writeString(Path.of(file), "{\"id\":\"mplab-debugger-fixes-5\",\"pid\":" + ProcessHandle.current().pid() + ",\"status\":\"" + (rejected ? "rejected" : "applied") + "\",\"original_class_sha256\":\"" + REVIEWED + "\",\"classes\":{" + classes + "}}");
        } catch (Exception failure) {
            throw new IllegalStateException("PP cannot attest the instruction breakpoint fix", failure);
        }
    }
    public static void premain(String options, Instrumentation instrumentation) {
        installCauseRuntime(instrumentation);
        final boolean trace = "1".equals(System.getenv("PP_HARDWARE_BACKEND_TRACE"));
        if (trace) enableThreadDiagnostics(instrumentation);
        instrumentation.addTransformer(new ClassFileTransformer() {
            @Override public byte[] transform(ClassLoader loader, String name, Class<?> redefined, ProtectionDomain domain, byte[] bytes) {
                if (!HASHES.containsKey(name)) return null;
                String hash = "unreadable";
                try {
                    hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
                    if (!HASHES.get(name).equals(hash)) { receipt(name, "rejected-unreviewed-class", hash); return null; }
                    ClassReader reader = new ClassReader(bytes);
                    ClassWriter writer = new ClassWriter(reader, ClassWriter.COMPUTE_MAXS);
                    final int[] patched = {0};
                    reader.accept(new ClassVisitor(Opcodes.ASM8, writer) {
                        @Override public MethodVisitor visitMethod(int access, String method, String descriptor, String signature, String[] exceptions) {
                            MethodVisitor target = super.visitMethod(access, method, descriptor, signature, exceptions);
                            if (name.equals(HANDLER) && method.equals("Run") && descriptor.equals("(Lcom/microchip/mplab/mdbcore/RI4Tool/OperationBracket;)V")) return new MethodVisitor(Opcodes.ASM8, target) {
                                int runs;
                                @Override public void visitCode() {
                                    super.visitCode(); visitVarInsn(Opcodes.ALOAD, 0); visitInsn(Opcodes.ACONST_NULL); visitFieldInsn(Opcodes.PUTFIELD, HANDLER, "breakCP", "L" + CP + ";"); patched[0]++;
                                }
                                @Override public void visitMethodInsn(int opcode, String owner, String called, String desc, boolean itf) {
                                    if (called.equals("RunTarget") && desc.equals("(Lcom/microchip/mplab/libs/RI4ToolsController/interfaces/RunTimeInfo;)Z")) {
                                        visitVarInsn(Opcodes.ALOAD, 0); super.visitMethodInsn(Opcodes.INVOKESTATIC, CAUSE, "beforeRun", "(Ljava/lang/Object;)V", false); patched[0]++; runs++;
                                    }
                                    super.visitMethodInsn(opcode, owner, called, desc, itf);
                                }
                                @Override public void visitEnd() { if (runs != 1) throw new IllegalStateException("Reviewed native run boundary changed"); super.visitEnd(); }
                            };
                            if (name.equals(HANDLER) && method.equals("PostBreak") && descriptor.equals("()V")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) { @Override public void visitCode() { super.visitCode(); visitVarInsn(Opcodes.ALOAD, 0); visitMethodInsn(Opcodes.INVOKESTATIC, CAUSE, "afterHalt", "(Ljava/lang/Object;)V", false); } };
                            }
                            if (name.equals(HANDLER) && method.equals("setBreakReason") && descriptor.equals("()V")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) { @Override public void visitCode() {
                                    super.visitCode(); Label original = new Label();
                                    visitVarInsn(Opcodes.ALOAD, 0); visitMethodInsn(Opcodes.INVOKESTATIC, CAUSE, "firstCause", "(Ljava/lang/Object;)Ljava/lang/Object;", false); visitTypeInsn(Opcodes.CHECKCAST, CP); visitInsn(Opcodes.DUP); visitJumpInsn(Opcodes.IFNULL, original);
                                    visitVarInsn(Opcodes.ALOAD, 0); visitInsn(Opcodes.SWAP); visitFieldInsn(Opcodes.PUTFIELD, HANDLER, "breakCP", "L" + CP + ";"); visitInsn(Opcodes.RETURN);
                                    visitLabel(original); visitFrame(Opcodes.F_SAME1, 0, null, 1, new Object[]{CP}); visitInsn(Opcodes.POP);
                                } };
                            }
                            if (name.equals(ADAPTER) && method.equals("attachDataBreakpointObserver")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) {
                                    int returns;
                                    @Override public void visitInsn(int opcode) {
                                        if (opcode == Opcodes.RETURN) { for (int n = 0; n < 4; n++) visitVarInsn(Opcodes.ALOAD, n); visitMethodInsn(Opcodes.INVOKESTATIC, CAUSE, "registerData", "(Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;)V", false); returns++; }
                                        super.visitInsn(opcode);
                                    }
                                    @Override public void visitEnd() { if (returns != 2) throw new IllegalStateException("Reviewed data observer returns changed"); super.visitEnd(); }
                                };
                            }
                            if (name.equals(ADAPTER) && method.equals("detachDataBreakpointObserver")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) { @Override public void visitCode() { super.visitCode(); visitVarInsn(Opcodes.ALOAD, 0); visitVarInsn(Opcodes.ALOAD, 1); visitMethodInsn(Opcodes.INVOKESTATIC, CAUSE, "unregisterData", "(Ljava/lang/Object;Ljava/lang/Object;)V", false); } };
                            }
                            if (name.equals(ADAPTER) && method.equals("stoppedOnControlPoint")) return new MethodVisitor(Opcodes.ASM8, target) {
                                @Override public void visitCode() {
                                    super.visitCode();
                                    for (String field : new String[]{"nextStopEvent", "lastStopReason"}) {
                                        visitVarInsn(Opcodes.ALOAD, 0); visitFieldInsn(Opcodes.GETSTATIC, ADAPTER + "$NextStopEvent", "PAUSE", "L" + ADAPTER + "$NextStopEvent;"); visitFieldInsn(Opcodes.PUTFIELD, ADAPTER, field, "L" + ADAPTER + "$NextStopEvent;");
                                    }
                                    patched[0]++;
                                }
                                @Override public void visitMethodInsn(int opcode, String owner, String called, String desc, boolean itf) {
                                    if (called.equals("stoppedOnDataBreakpointEvent")) { visitInsn(Opcodes.POP); visitVarInsn(Opcodes.ALOAD, 0); visitVarInsn(Opcodes.ALOAD, 1); super.visitMethodInsn(Opcodes.INVOKESTATIC, CAUSE, "dataIds", "(Ljava/lang/Object;Ljava/lang/Object;)Ljava/util/List;", false); patched[0]++; }
                                    super.visitMethodInsn(opcode, owner, called, desc, itf);
                                }
                            };
                            if (name.equals(CORE) && (method.equals("ReadTargetMemory") || method.equals("ReadTargetMemoryExplicit"))) return new MethodVisitor(Opcodes.ASM8, target) {
                                int stateCalls;
                                @Override public void visitMethodInsn(int opcode, String owner, String called, String desc, boolean itf) {
                                    if (owner.equals(CORE) && called.equals("SetState")) {
                                        stateCalls++;
                                        // Preserve entry into READING. Only the original
                                        // finally restorations become conditional restores.
                                        if (stateCalls > 1) { called = "ppRestoreReadState"; patched[0]++; }
                                    }
                                    super.visitMethodInsn(opcode, owner, called, desc, itf);
                                }
                                @Override public void visitEnd() {
                                    if (stateCalls != (method.equals("ReadTargetMemory") ? 4 : 3)) throw new IllegalStateException("Reviewed read-state sites changed");
                                    super.visitEnd();
                                }
                            };
                            if (name.equals(CORE) && method.equals("Update") && descriptor.equals("(Ljava/lang/Object;)V")) return new MethodVisitor(Opcodes.ASM8, target) {
                                int reads, checked;
                                String expected;
                                @Override public void visitFieldInsn(int opcode, String owner, String field, String desc) {
                                    if (expected != null) {
                                        if (opcode != Opcodes.GETSTATIC || !owner.equals(STATE) || !field.equals(expected)) throw new IllegalStateException("Reviewed halt-state guard changed");
                                        checked++; expected = null;
                                    }
                                    if (opcode == Opcodes.GETFIELD && owner.equals(CORE) && field.equals("state")) {
                                        reads++;
                                        if (reads <= 4) expected = reads % 2 == 1 ? "RUNNING" : "HALTING";
                                        if (reads == 1 || reads == 3) {
                                            super.visitMethodInsn(Opcodes.INVOKESPECIAL, CORE, "ppHaltCompatibleState", "()L" + STATE + ";", false);
                                            patched[0]++;return;
                                        }
                                    }
                                    super.visitFieldInsn(opcode, owner, field, desc);
                                }
                                @Override public void visitEnd() {
                                    if (checked != 4) throw new IllegalStateException("Reviewed halt-state guard count changed");
                                    super.visitEnd();
                                }
                            };
                            if (trace && name.equals(OWNER) && method.equals("<init>") && descriptor.equals("(Ljava/lang/String;Lcom/microchip/crownking/Pair;Lcom/microchip/mplab/mdbcore/assemblies/Assembly;Z)V")) {
                                return new MethodVisitor(Opcodes.ASM8, target) {
                                    @Override public void visitInsn(int opcode) {
                                        if (opcode == Opcodes.RETURN) {
                                            // Register once after construction, not at run():
                                            // diagnostic memory barriers must not change each
                                            // continue's timing or state visibility.
                                            super.visitTypeInsn(Opcodes.NEW, "java/lang/ref/WeakReference");
                                            super.visitInsn(Opcodes.DUP);
                                            super.visitVarInsn(Opcodes.ALOAD, 0);
                                            super.visitMethodInsn(Opcodes.INVOKESPECIAL, "java/lang/ref/WeakReference", "<init>", "(Ljava/lang/Object;)V", false);
                                            super.visitFieldInsn(Opcodes.PUTSTATIC, OWNER, "ppDiagnosticInstance", "Ljava/lang/ref/WeakReference;");
                                            patched[0]++;
                                        }
                                        super.visitInsn(opcode);
                                    }
                                };
                            }
                            if (name.equals(RUNLOOP) && method.equals("PreRun") && descriptor.equals("()V")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) {
                                    @Override public void visitCode() {
                                        super.visitCode();
                                        visitVarInsn(Opcodes.ALOAD, 0);
                                        visitMethodInsn(Opcodes.INVOKESPECIAL, RUNLOOP, "ppAwaitPreviousPoller", "()V", false);
                                    }
                                };
                            }
                            if (name.equals(DATA) && method.equals("<init>")) return new MethodVisitor(Opcodes.ASM8, target) {
                                boolean atomicInteger;
                                @Override public void visitTypeInsn(int opcode, String type) {
                                    if (opcode == Opcodes.NEW && type.equals("java/util/concurrent/atomic/AtomicInteger")) atomicInteger = true;
                                    super.visitTypeInsn(opcode, type);
                                }
                                @Override public void visitInsn(int opcode) {
                                    if (atomicInteger && opcode == Opcodes.ICONST_1) { super.visitLdcInsn(1000000000); patched[0]++; }
                                    else super.visitInsn(opcode);
                                }
                                @Override public void visitMethodInsn(int opcode, String owner, String called, String desc, boolean itf) {
                                    super.visitMethodInsn(opcode, owner, called, desc, itf);
                                    if (owner.equals("java/util/concurrent/atomic/AtomicInteger") && called.equals("<init>")) atomicInteger = false;
                                }
                            };
                            if (name.equals(SUBPROGRAM) && method.equals("containsAddress") && descriptor.equals("(JZ)Z")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) {
                                    @Override public void visitCode() {
                                        super.visitCode();
                                        Label original = new Label();
                                        // This device boots a vector table at zero, not code.
                                        // Keep range-list subprograms; reject discarded direct
                                        // low_pc=0 entries that overlap unrelated live functions.
                                        visitVarInsn(Opcodes.ALOAD, 0);
                                        visitFieldInsn(Opcodes.GETFIELD, SUBPROGRAM, "loPCAddr", "J");
                                        visitInsn(Opcodes.LCONST_0);
                                        visitInsn(Opcodes.LCMP);
                                        visitJumpInsn(Opcodes.IFNE, original);
                                        visitVarInsn(Opcodes.ALOAD, 0);
                                        visitMethodInsn(Opcodes.INVOKEVIRTUAL, SUBPROGRAM, "hasRanges", "()Z", false);
                                        visitJumpInsn(Opcodes.IFNE, original);
                                        visitInsn(Opcodes.ICONST_0);
                                        visitInsn(Opcodes.IRETURN);
                                        visitLabel(original);
                                        visitFrame(Opcodes.F_SAME, 0, null, 0, null);
                                    }
                                };
                            }
                            if (name.equals(RANGES) && method.equals("getCompilationUnitOffset") && descriptor.equals("(JLjava/util/Optional;)J")) return new MethodVisitor(Opcodes.ASM8, target) {
                                @Override public void visitMethodInsn(int opcode, String owner, String called, String desc, boolean itf) {
                                    if (owner.endsWith("/AddressRange") && called.equals("getLength") && desc.equals("()J")) {
                                        // Multiply length by a positive-address flag without
                                        // adding control flow or changing stack-map frames.
                                        super.visitInsn(Opcodes.DUP);
                                        super.visitMethodInsn(opcode, owner, "getAddress", "()J", itf);
                                        super.visitInsn(Opcodes.LCONST_0);
                                        super.visitMethodInsn(Opcodes.INVOKESTATIC, "java/lang/Math", "max", "(JJ)J", false);
                                        super.visitInsn(Opcodes.LCONST_1);
                                        super.visitMethodInsn(Opcodes.INVOKESTATIC, "java/lang/Math", "min", "(JJ)J", false);
                                        super.visitInsn(Opcodes.DUP2_X1);
                                        super.visitInsn(Opcodes.POP2);
                                        super.visitMethodInsn(opcode, owner, called, desc, itf);
                                        super.visitInsn(Opcodes.LMUL); patched[0]++;
                                    } else super.visitMethodInsn(opcode, owner, called, desc, itf);
                                }
                            };
                            if (name.equals(LINES) && method.equals("AppendRow") && descriptor.equals("()V")) {
                                patched[0]++;
                                return new MethodVisitor(Opcodes.ASM8, target) {
                                    @Override public void visitCode() {
                                        super.visitCode();
                                        // Preserve the decoder's existing sequence-valid flag.
                                        // Once a discarded sequence starts at zero, its later
                                        // rows stay invalid until the decoder's own Reset().
                                        visitVarInsn(Opcodes.ALOAD, 0);
                                        visitVarInsn(Opcodes.ALOAD, 0);
                                        visitFieldInsn(Opcodes.GETFIELD, LINES, "record_line", "Z");
                                        visitVarInsn(Opcodes.ALOAD, 0);
                                        visitFieldInsn(Opcodes.GETFIELD, LINES, "address", "J");
                                        visitInsn(Opcodes.LCONST_0);
                                        visitInsn(Opcodes.LCMP);
                                        visitInsn(Opcodes.ICONST_1);
                                        visitInsn(Opcodes.IAND);
                                        visitInsn(Opcodes.IAND);
                                        visitFieldInsn(Opcodes.PUTFIELD, LINES, "record_line", "Z");
                                    }
                                };
                            }
                            if (!name.equals(OWNER) || !method.equals("clearBP") || !descriptor.equals("(L" + BP + ";)V")) return target;
                            patched[0]++;
                            return new MethodVisitor(Opcodes.ASM8, target) {
                                @Override public void visitCode() {
                                    super.visitCode();
                                    Label original = new Label();
                                    visitVarInsn(Opcodes.ALOAD, 1);
                                    visitJumpInsn(Opcodes.IFNULL, original);
                                    visitVarInsn(Opcodes.ALOAD, 1);
                                    visitFieldInsn(Opcodes.GETFIELD, BP, "instructionReference", "Ljava/lang/String;");
                                    visitJumpInsn(Opcodes.IFNULL, original);
                                    visitVarInsn(Opcodes.ALOAD, 1);
                                    visitFieldInsn(Opcodes.GETFIELD, BP, "id", "Ljava/lang/Long;");
                                    visitJumpInsn(Opcodes.IFNULL, original);
                                    visitVarInsn(Opcodes.ALOAD, 0);
                                    visitVarInsn(Opcodes.ALOAD, 1);
                                    visitFieldInsn(Opcodes.GETFIELD, BP, "id", "Ljava/lang/Long;");
                                    visitMethodInsn(Opcodes.INVOKEVIRTUAL, "java/lang/Long", "intValue", "()I", false);
                                    visitMethodInsn(Opcodes.INVOKEVIRTUAL, OWNER, "clearBP", "(I)V", false);
                                    visitInsn(Opcodes.RETURN);
                                    visitLabel(original);
                                    visitFrame(Opcodes.F_SAME, 0, null, 0, null);
                                }
                            };
                        }
                        @Override public void visitEnd() {
                            if (name.equals(RUNLOOP)) emitPollerCleanup(this);
                            if (name.equals(CORE)) emitReadStateMethods(this);
                            if (trace && name.equals(OWNER)) super.visitField(Opcodes.ACC_PRIVATE | Opcodes.ACC_STATIC | Opcodes.ACC_VOLATILE, "ppDiagnosticInstance", "Ljava/lang/ref/WeakReference;", null, null).visitEnd();
                            super.visitEnd();
                        }
                    }, 0);
                    int expected = name.equals(HANDLER) ? 4 : name.equals(ADAPTER) ? 4 : name.equals(CORE) ? 7 : name.equals(RANGES) || trace && name.equals(OWNER) ? 2 : 1;
                    if (patched[0] != expected) throw new IllegalStateException("Reviewed transformation site count changed");
                    byte[] result = writer.toByteArray();
                    receipt(name, "applied", hash);
                    return result;
                } catch (Throwable failure) {
                    receipt(name, "rejected-transform", hash);
                    return null;
                }
            }
        });
    }
    private static void installCauseRuntime(Instrumentation instrumentation) {
        try {
            Path runtime = Path.of(System.getenv("PP_MPLAB_BP_FIX_RECEIPT")).getParent().resolve("pp-watchpoint-runtime.jar");
            Path agent = Path.of(InstructionBreakpointFix.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            int copied = 0;
            try (var source = new java.util.jar.JarFile(agent.toFile()); var output = new java.util.jar.JarOutputStream(Files.newOutputStream(runtime))) {
                var entries = source.entries();
                while (entries.hasMoreElements()) {
                    var entry = entries.nextElement();
                    if (!entry.getName().startsWith(CAUSE) || !entry.getName().endsWith(".class")) continue;
                    output.putNextEntry(new java.util.jar.JarEntry(entry.getName()));
                    try (var input = source.getInputStream(entry)) { input.transferTo(output); }
                    output.closeEntry(); copied++;
                }
            }
            if (copied != 3) throw new IllegalStateException("Reviewed native cause runtime classes changed");
            // Only PP's dependency-free cause helper reaches bootstrap, not the
            // ASM transformer or vendor classes. NetBeans module loaders can
            // resolve this one shared helper without duplicate agent classes.
            instrumentation.appendToBootstrapClassLoaderSearch(new java.util.jar.JarFile(runtime.toFile()));
        } catch (Exception failure) { throw new IllegalStateException("Cannot prepare the owned native watchpoint runtime", failure); }
    }
    private static void emitReadStateMethods(ClassVisitor owner) {
        MethodVisitor m = owner.visitMethod(Opcodes.ACC_PRIVATE, "ppRestoreReadState", "(L" + STATE + ";)L" + STATE + ";", null, null);
        m.visitCode();
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, CORE, "statechange", "Ljava/lang/Object;");
        m.visitInsn(Opcodes.DUP);m.visitVarInsn(Opcodes.ASTORE, 2);m.visitInsn(Opcodes.MONITORENTER);
        Label start = new Label(), unchanged = new Label(), end = new Label(), handler = new Label();
        m.visitTryCatchBlock(start, end, handler, null);
        m.visitLabel(start);
        m.visitVarInsn(Opcodes.ALOAD, 0);m.visitFieldInsn(Opcodes.GETFIELD, CORE, "state", "L" + STATE + ";");m.visitVarInsn(Opcodes.ASTORE, 3);
        m.visitVarInsn(Opcodes.ALOAD, 3);m.visitFieldInsn(Opcodes.GETSTATIC, STATE, "READING", "L" + STATE + ";");m.visitJumpInsn(Opcodes.IF_ACMPNE, unchanged);
        m.visitVarInsn(Opcodes.ALOAD, 0);m.visitVarInsn(Opcodes.ALOAD, 1);
        m.visitMethodInsn(Opcodes.INVOKESPECIAL, CORE, "SetState", "(L" + STATE + ";)L" + STATE + ";", false);m.visitInsn(Opcodes.POP);
        m.visitLabel(unchanged);m.visitFrame(Opcodes.F_APPEND, 2, new Object[]{"java/lang/Object", STATE}, 0, null);
        m.visitLabel(end);m.visitVarInsn(Opcodes.ALOAD, 2);m.visitInsn(Opcodes.MONITOREXIT);m.visitVarInsn(Opcodes.ALOAD, 3);m.visitInsn(Opcodes.ARETURN);
        m.visitLabel(handler);m.visitFrame(Opcodes.F_FULL, 3, new Object[]{CORE, STATE, "java/lang/Object"}, 1, new Object[]{"java/lang/Throwable"});
        m.visitVarInsn(Opcodes.ASTORE, 3);m.visitVarInsn(Opcodes.ALOAD, 2);m.visitInsn(Opcodes.MONITOREXIT);m.visitVarInsn(Opcodes.ALOAD, 3);m.visitInsn(Opcodes.ATHROW);
        m.visitMaxs(0, 0);m.visitEnd();
        m = owner.visitMethod(Opcodes.ACC_PRIVATE, "ppHaltCompatibleState", "()L" + STATE + ";", null, null);
        m.visitCode();m.visitVarInsn(Opcodes.ALOAD, 0);m.visitFieldInsn(Opcodes.GETFIELD, CORE, "state", "L" + STATE + ";");m.visitInsn(Opcodes.DUP);
        Label done = new Label();m.visitFieldInsn(Opcodes.GETSTATIC, STATE, "READING", "L" + STATE + ";");m.visitJumpInsn(Opcodes.IF_ACMPNE, done);
        m.visitInsn(Opcodes.POP);m.visitFieldInsn(Opcodes.GETSTATIC, STATE, "RUNNING", "L" + STATE + ";");
        m.visitLabel(done);m.visitFrame(Opcodes.F_SAME1, 0, null, 1, new Object[]{STATE});m.visitInsn(Opcodes.ARETURN);m.visitMaxs(0, 0);m.visitEnd();
    }
    private static void emitPollerCleanup(ClassVisitor owner) {
        // The reviewed loop shares its event/lock across runs but only asks
        // the old interrupt helper to stop. Join it before PreRun replaces
        // those references. No controller/target calls or polling delays.
        MethodVisitor m = owner.visitMethod(Opcodes.ACC_PRIVATE, "ppAwaitPreviousPoller", "()V", null, new String[]{"java/lang/InterruptedException"});
        m.visitCode();
        Label ready = new Label(), loop = new Label(), done = new Label();
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "RunThread", "Ljava/lang/Thread;");
        m.visitJumpInsn(Opcodes.IFNULL, done);
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "RunThread", "Ljava/lang/Thread;");
        m.visitMethodInsn(Opcodes.INVOKEVIRTUAL, "java/lang/Thread", "isAlive", "()Z", false);
        m.visitJumpInsn(Opcodes.IFEQ, done);
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "RunThread", "Ljava/lang/Thread;");
        m.visitMethodInsn(Opcodes.INVOKESTATIC, "java/lang/Thread", "currentThread", "()Ljava/lang/Thread;", false);
        m.visitJumpInsn(Opcodes.IF_ACMPNE, ready);
        emitFailure(m, "PP cannot reuse the active run-loop interrupt thread");
        m.visitLabel(ready);
        m.visitFrame(Opcodes.F_SAME, 0, null, 0, null);
        m.visitMethodInsn(Opcodes.INVOKESTATIC, "java/lang/System", "nanoTime", "()J", false);
        m.visitLdcInsn(1000000000L);
        m.visitInsn(Opcodes.LADD);
        m.visitVarInsn(Opcodes.LSTORE, 1);
        m.visitLabel(loop);
        m.visitFrame(Opcodes.F_APPEND, 1, new Object[]{Opcodes.LONG}, 0, null);
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "InterruptThread", "L" + RUNLOOP + "$RunInterruptThread;");
        m.visitMethodInsn(Opcodes.INVOKEVIRTUAL, RUNLOOP + "$RunInterruptThread", "StoppRunning", "()V", false);
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "RunThread", "Ljava/lang/Thread;");
        m.visitMethodInsn(Opcodes.INVOKEVIRTUAL, "java/lang/Thread", "interrupt", "()V", false);
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "RunThread", "Ljava/lang/Thread;");
        m.visitLdcInsn(10L);
        m.visitMethodInsn(Opcodes.INVOKEVIRTUAL, "java/lang/Thread", "join", "(J)V", false);
        m.visitVarInsn(Opcodes.ALOAD, 0);
        m.visitFieldInsn(Opcodes.GETFIELD, RUNLOOP, "RunThread", "Ljava/lang/Thread;");
        m.visitMethodInsn(Opcodes.INVOKEVIRTUAL, "java/lang/Thread", "isAlive", "()Z", false);
        m.visitJumpInsn(Opcodes.IFEQ, done);
        m.visitMethodInsn(Opcodes.INVOKESTATIC, "java/lang/System", "nanoTime", "()J", false);
        m.visitVarInsn(Opcodes.LLOAD, 1);
        m.visitInsn(Opcodes.LSUB);
        m.visitInsn(Opcodes.LCONST_0);
        m.visitInsn(Opcodes.LCMP);
        m.visitJumpInsn(Opcodes.IFLT, loop);
        emitFailure(m, "PP previous run-loop interrupt thread did not stop within 1000 ms");
        m.visitLabel(done);
        m.visitFrame(Opcodes.F_CHOP, 1, null, 0, null);
        m.visitInsn(Opcodes.RETURN);
        m.visitMaxs(0, 0);
        m.visitEnd();
    }
    private static void emitFailure(MethodVisitor m, String message) {
        m.visitTypeInsn(Opcodes.NEW, "java/lang/IllegalStateException");
        m.visitInsn(Opcodes.DUP);
        m.visitLdcInsn(message);
        m.visitMethodInsn(Opcodes.INVOKESPECIAL, "java/lang/IllegalStateException", "<init>", "(Ljava/lang/String;)V", false);
        m.visitInsn(Opcodes.ATHROW);
    }
    private static void enableThreadDiagnostics(Instrumentation instrumentation) {
        String receipt = System.getenv("PP_MPLAB_BP_FIX_RECEIPT");
        if (receipt == null) return;
        Path root = Path.of(receipt).getParent();
        new Timer("PP owned debugger thread diagnostics", true).schedule(new TimerTask() {
            String last = "";
            @Override public void run() {
                try {
                    pollDebugStatus(instrumentation, root);
                    Path request = root.resolve("pp-thread-dump.request");
                    if (!Files.isRegularFile(request) || !runLoopLoaded()) return;
                    String nonce = Files.readString(request).trim();
                    if (!nonce.matches("[a-f0-9]{32}") || nonce.equals(last)) return;
                    last = nonce;
                    StringBuilder rows = new StringBuilder();
                    for (Map.Entry<Thread, StackTraceElement[]> entry : Thread.getAllStackTraces().entrySet()) {
                        Thread thread = entry.getKey();
                        boolean relevant = thread.getName().startsWith("MPLAB_Debugger Run - ") || thread.getName().startsWith("Interrupt thread ");
                        for (StackTraceElement frame : entry.getValue()) relevant |= frame.getClassName().startsWith("com.microchip.");
                        if (!relevant) continue;
                        if (rows.length() != 0) rows.append(',');
                        rows.append("{\"name\":").append(quote(thread.getName())).append(",\"state\":").append(quote(thread.getState().name())).append(",\"frames\":[");
                        boolean first = true;
                        for (StackTraceElement frame : entry.getValue()) {
                            if (!first) rows.append(',');
                            first = false;
                            rows.append(quote(frame.toString()));
                        }
                        rows.append("]}");
                    }
                    Files.writeString(root.resolve("pp-thread-dump.json"), "{\"nonce\":\"" + nonce + "\",\"pid\":" + ProcessHandle.current().pid() + ",\"at_ms\":" + System.currentTimeMillis() + ",\"native_state\":" + nativeState(instrumentation) + ",\"threads\":[" + rows + "]}");
                } catch (Exception ignored) { /* Diagnostic failure never controls the target. */ }
            }
        }, 250L, 250L);
    }
    private static synchronized boolean runLoopLoaded() { String value = RECEIPTS.get(RUNLOOP); return value != null && value.contains("\"status\":\"applied\""); }
    private static String lastDebugNonce = "";
    private static void pollDebugStatus(Instrumentation instrumentation, Path root) throws Exception {
        Path request = root.resolve("pp-debug-status.request");
        if (!Files.isRegularFile(request) || !runLoopLoaded()) return;
        String command = Files.readString(request).trim();
        if (!command.matches("[a-f0-9]{32} (read|clear-dfsr)")) return;
        String nonce = command.substring(0, 32);
        if (nonce.equals(lastDebugNonce)) return;
        lastDebugNonce = nonce;
        String result;
        try { result = debugStatus(diagnosticInstance(instrumentation), command.substring(33)); }
        catch (Exception failure) { result = "{\"ok\":false,\"error\":" + quote(failure.toString()) + "}"; }
        Files.writeString(root.resolve("pp-debug-status.json"), "{\"nonce\":\"" + nonce + "\",\"pid\":" + ProcessHandle.current().pid() + ",\"at_ms\":" + System.currentTimeMillis() + ",\"controller_io\":true,\"result\":" + result + "}");
    }
    private static Object diagnosticInstance(Instrumentation instrumentation) throws Exception {
        for (Class<?> type : instrumentation.getAllLoadedClasses()) {
            if (!type.getName().equals(OWNER.replace('/', '.'))) continue;
            java.lang.reflect.Field instance = type.getDeclaredField("ppDiagnosticInstance");
            instance.setAccessible(true);
            java.lang.ref.WeakReference<?> reference = (java.lang.ref.WeakReference<?>)instance.get(null);
            return reference == null ? null : reference.get();
        }
        return null;
    }
    // Explicit qualification-only controller I/O. The separate fixed command
    // file is never written by ordinary thread/state diagnostics. No arbitrary
    // address, memory type or write value is accepted.
    private static String debugStatus(Object wrapper, String action) throws Exception {
        if (!action.equals("read") && !action.equals("clear-dfsr")) throw new IllegalArgumentException("Unknown debug-status action");
        if (wrapper == null) throw new IllegalStateException("No reviewed debugger instance");
        Object mdb = field(wrapper, "mdb");
        synchronized (field(mdb, "readTargetMemSync")) {
            synchronized (field(mdb, "statechange")) {
                if (!"HALTED".equals(String.valueOf(field(wrapper, "sessionState"))) || !"READY".equals(String.valueOf(field(mdb, "state")))) throw new IllegalStateException("Debug-status probe requires a stopped READY session");
                Object handler = field(field(mdb, "dbgtool"), "DebugHndlr");
                Object controller = field(handler, "DebugInt");
                ClassLoader loader = controller.getClass().getClassLoader();
                Class<?> api = Class.forName("com.microchip.mplab.libs.RI4ToolsController.interfaces.RI4DebugInterface", false, loader);
                Class<?> type = Class.forName("com.microchip.mplab.libs.RI4ToolsController.MemoryTypes$Type", false, loader);
                Object memory = type.getField("Emulation").get(null);
                java.lang.reflect.Method read = api.getMethod("DebugReadTargetMemory", type, long.class, long.class, byte[].class);
                if (action.equals("clear-dfsr")) {
                    java.lang.reflect.Method write = api.getMethod("DebugWriteTargetMemory", type, long.class, long.class, byte[].class);
                    if (!Boolean.TRUE.equals(write.invoke(controller, memory, 0xe000ed30L, 0xe000ed33L, new byte[]{31, 0, 0, 0}))) throw new IllegalStateException("Controller rejected DFSR clear");
                }
                String[] names = {"DHCSR", "DFSR", "DWT_CTRL", "COMP0", "MASK0", "FUNCTION0", "COMP1", "MASK1", "FUNCTION1"};
                long[] addresses = {0xe000edf0L, 0xe000ed30L, 0xe0001000L, 0xe0001020L, 0xe0001024L, 0xe0001028L, 0xe0001030L, 0xe0001034L, 0xe0001038L};
                StringBuilder registers = new StringBuilder();
                boolean ok = true;
                for (int i = 0; i < names.length; i++) {
                    if (registers.length() != 0) registers.append(',');
                    registers.append(quote(names[i])).append(":{\"address\":").append(addresses[i]);
                    try {
                        byte[] data = new byte[4];
                        if (!Boolean.TRUE.equals(read.invoke(controller, memory, addresses[i], addresses[i] + 3L, data))) throw new IllegalStateException("Controller rejected read");
                        long value = Integer.toUnsignedLong(java.nio.ByteBuffer.wrap(data).order(java.nio.ByteOrder.LITTLE_ENDIAN).getInt());
                        registers.append(",\"ok\":true,\"value\":").append(value);
                    } catch (Exception failure) { ok = false; registers.append(",\"ok\":false,\"error\":").append(quote(failure.toString())); }
                    registers.append('}');
                }
                return "{\"ok\":" + ok + ",\"action\":" + quote(action) + ",\"debugger_module\":" + scalar(field(handler, "DbgrModule")) + ",\"controller\":" + scalar(controller) + ",\"controller_delegate\":" + scalar(field(controller, "debug")) + ",\"registers\":{" + registers + "}}";
            }
        }
    }
    private static Object field(Object object, String name) throws Exception {
        for (Class<?> type = object.getClass(); type != null; type = type.getSuperclass()) {
            try {
                java.lang.reflect.Field value = type.getDeclaredField(name);
                value.setAccessible(true);
                return value.get(object);
            } catch (NoSuchFieldException absent) { /* Try the reviewed superclass. */ }
        }
        return "<missing-field>";
    }
    private static String scalar(Object value) {
        if (value == null) return "null";
        if (value instanceof Number || value instanceof Boolean) return value.toString();
        return quote(value instanceof Enum<?> ? ((Enum<?>)value).name() : value instanceof String ? (String)value : value.getClass().getName());
    }
    private static String fields(Object object, String... names) throws Exception {
        if (object == null || object instanceof String) return scalar(object);
        StringBuilder value = new StringBuilder("{");
        for (String name : names) {
            if (value.length() > 1) value.append(',');
            value.append(quote(name)).append(':').append(scalar(field(object, name)));
        }
        return value.append('}').toString();
    }
    private static String nativeState(Instrumentation instrumentation) {
        try {
            for (Class<?> type : instrumentation.getAllLoadedClasses()) {
                if (!type.getName().equals(OWNER.replace('/', '.'))) continue;
                java.lang.reflect.Field instance = type.getDeclaredField("ppDiagnosticInstance");
                instance.setAccessible(true);
                java.lang.ref.WeakReference<?> reference = (java.lang.ref.WeakReference<?>)instance.get(null);
                Object wrapper = reference == null ? null : reference.get();
                if (wrapper == null) return "null";
                Object mdb = field(wrapper, "mdb");
                Object handler = field(field(mdb, "dbgtool"), "DebugHndlr");
                return "{\"adapter\":" + fields(wrapper, "sessionState", "lastToolEvent") + ",\"mdb\":" + fields(mdb, "state", "_pc", "pausecount", "debuggerIsHalting") +
                    ",\"halt_event\":" + fields(field(mdb, "HALT_EVENT"), "event", "requestedAction") +
                    ",\"script_debug\":" + fields(field(field(wrapper, "scriptMediator"), "deb"), "isSilentHalt") +
                    ",\"run_loop\":" + fields(field(handler, "RunLoop"), "StopRunning", "PauseRunLoop", "IsRunLoopPaused", "DoingStreamingData", "PauseReason") +
                    ",\"controller_type\":" + scalar(field(handler, "DebugInt")) + "}";
            }
        } catch (Exception failure) { return "{\"error\":" + quote(failure.getClass().getName()) + "}"; }
        return "null";
    }
    private static String quote(String value) {
        return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n").replace("\r", "\\r") + "\"";
    }
}

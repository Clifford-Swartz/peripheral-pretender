# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Renode's GDB provider with a loopback listener instead of IPAddress.Any.

Renode 1.17 exposes StartGdbServer(SocketServerProvider), but its provider's
Start(port) hardcodes Any. This compatibility adapter supplies its managed
socket/listener before using the public GDB API. It validates the private
member shapes before opening a socket and never falls back to an Any bind.
Remove the adapter when Renode exposes a supported bind-address parameter.
"""
from pathlib import Path


def listener_script(port: int, receipt: Path) -> str:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('GDB requires a bounded TCP port')
    return _SCRIPT.replace('__PORT__', str(port)).replace('__RECEIPT__', repr(receipt.resolve().as_posix()))


# Executed by Renode's IronPython, not the host Python. Local variables keep
# the listener delegate bound to this provider even if another script loads.
_SCRIPT = '''\
import clr
clr.AddReference('System.Net.Primitives')
clr.AddReference('System.Net.Sockets')
clr.AddReference('System.Threading.Thread')
from System.IO import File
from System.Net import IPAddress, IPEndPoint
from System.Net.Sockets import AddressFamily, SocketType, ProtocolType, Socket
from System.Reflection import BindingFlags
from System.Threading import Thread, ThreadStart
from Antmicro.Renode.Sockets import SocketsManager
from Antmicro.Renode.Utilities import SocketServerProvider
from Antmicro.Renode.Core import EmulationManager

def _pp_start_local_gdb(machine, port, receipt):
    provider = SocketServerProvider(False, False, 'PP-GDB')
    kind = provider.GetType()
    flags = BindingFlags.Instance | BindingFlags.NonPublic
    server_field = kind.GetField('server', flags)
    thread_field = kind.GetField('listenerThread', flags)
    listener_method = kind.GetMethod('ListenerThreadBody', flags)
    if (server_field is None or server_field.FieldType != clr.GetClrType(Socket)
        or thread_field is None or thread_field.FieldType != clr.GetClrType(Thread)
        or listener_method is None or len(listener_method.GetParameters()) != 0
        or listener_method.ReturnType.FullName != 'System.Void'):
        raise Exception('Renode local GDB provider is incompatible; no listener opened')
    server = SocketsManager.Instance.AcquireSocket(None, AddressFamily.InterNetwork,
        SocketType.Stream, ProtocolType.Tcp, IPEndPoint(IPAddress.Loopback, port),
        nameAppendix='PP-GDB', listeningBacklog=1)
    try:
        if server.LocalEndPoint.Address != IPAddress.Loopback:
            raise Exception('Renode GDB listener is not loopback')
        server_field.SetValue(provider, server)
        # Attach during the first connection callback. The provider overload
        # represents an already connected stream; constructing it earlier
        # would subscribe the CPU's halt handler twice on the first client.
        attached = [False]
        def accept(stream):
            if not attached[0]:
                machine.StartGdbServer(provider)
                attached[0] = True
                EmulationManager.Instance.CurrentEmulation.StartAll()
        provider.ConnectionAccepted += accept
        thread = Thread(ThreadStart(lambda: listener_method.Invoke(provider, None)))
        thread.IsBackground = True
        thread.Name = 'PP loopback GDB'
        thread.Start()
        thread_field.SetValue(provider, thread)
        File.WriteAllText(receipt, str(server.LocalEndPoint))
    except:
        SocketsManager.Instance.TryDropSocket(server)
        raise

_pp_start_local_gdb(monitor.Machine, __PORT__, __RECEIPT__)
'''

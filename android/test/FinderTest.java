package com.github.chairman2s.eo1frame;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;

/** Plain Java, run by build.sh, with a stand-in for the server on this computer. */
public class FinderTest {
    static void check(boolean ok, String what) {
        if (!ok) throw new AssertionError(what);
    }

    /** Answers every request with this name. */
    static ServerSocket serve(String name) throws IOException {
        ServerSocket s = new ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"));
        String body = "{\"name\":\"" + name + "\",\"version\":\"0.1.0\"}";
        Thread t = new Thread(() -> {
            while (true) {
                try (Socket c = s.accept()) {
                    c.setSoTimeout(200);
                    try {
                        c.getInputStream().read(new byte[2048]);
                    } catch (IOException e) { // a knock without a question
                    }
                    c.getOutputStream().write(("HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: " + body.length()
                            + "\r\n\r\n" + body).getBytes());
                } catch (IOException e) {
                    if (s.isClosed()) return;
                }
            }
        });
        t.setDaemon(true);
        t.start();
        return s;
    }

    public static void main(String[] a) throws Exception {
        List<String> near = Finder.around(new byte[] {(byte) 192, (byte) 168, 1, (byte) 200});
        check(near.size() == 253 && near.contains("192.168.1.1") && near.contains("192.168.1.254"), "the whole /24");
        check(!near.contains("192.168.1.200") && !near.contains("192.168.1.255"), "not ourselves, nor everyone");

        check(Finder.port("ChairFrame 8090") == 8090, "an answer");
        for (String bad : new String[] {"", "ChairFrame?", "ChairFrame", "ChairFrame x", "ChairFrame 0", "ChairFrame 70000"})
            check(Finder.port(bad) == -1, bad);

        ServerSocket ours = serve("ChairFrame-Server"), other = serve("Something else");
        String url = "http://127.0.0.1:" + ours.getLocalPort();
        LinkedHashSet<String> hosts = new LinkedHashSet<>(Arrays.asList("127.0.0.2", "127.0.0.1"));
        check(Finder.knock(hosts, ours.getLocalPort()).equals(Collections.singletonList(url)), "knocking finds it");
        check(Finder.knock(hosts, other.getLocalPort()).isEmpty(), "not something else at the same port");

        InetAddress here = InetAddress.getByName("127.0.0.1");
        try (DatagramSocket udp = new DatagramSocket(0, here)) {
            Thread t = new Thread(() -> {
                try {
                    while (true) {
                        DatagramPacket p = new DatagramPacket(new byte[64], 64);
                        udp.receive(p);
                        byte[] answer = ("ChairFrame " + ours.getLocalPort()).getBytes();
                        udp.send(new DatagramPacket(answer, answer.length, p.getSocketAddress()));
                    }
                } catch (IOException e) { // closed
                }
            });
            t.setDaemon(true);
            t.start();
            check(Finder.ask(Collections.singleton(here), udp.getLocalPort()).equals(Collections.singletonList(url)),
                    "asking finds it, once");
        }
        ours.close();
        other.close();
        System.out.println("FinderTest: ok");
    }
}

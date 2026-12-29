package tieout.connect;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.List;
import org.apache.hc.client5.http.SystemDefaultDnsResolver;

/**
 * 인터넷에 공개된 주소로만 접속하게 한다. 이용자가 적은 주소를 서버가 대신 열 때, 서버 안쪽 망이나
 * 클라우드의 관리 주소를 열지 못하게 막는다. 접속할 때 쓰는 주소를 여기서 돌려주므로, 확인한 뒤에
 * DNS 답을 바꿔도 소용없다.
 */
final class PublicAddresses extends SystemDefaultDnsResolver {

    /** 인터넷에 쓰지 않거나 다른 주소를 감싼 IPv4 대역. RFC 6890. */
    private static final List<int[]> CLOSED_V4 = List.of(
            new int[] {0, 8}, new int[] {100 << 24 | 64 << 16, 10}, new int[] {192 << 24, 24},
            new int[] {192 << 24 | 2 << 8, 24}, new int[] {192 << 24 | 88 << 16 | 99 << 8, 24},
            new int[] {198 << 24 | 18 << 16, 15}, new int[] {198 << 24 | 51 << 16 | 100 << 8, 24},
            new int[] {203 << 24 | 113 << 8, 24}, new int[] {240 << 24, 4});

    @Override
    public InetAddress[] resolve(String host) throws UnknownHostException {
        InetAddress[] addresses = super.resolve(host);
        for (InetAddress address : addresses) {
            if (!isPublic(address)) {
                throw new UnknownHostException("공개된 주소가 아님");
            }
        }
        return addresses;
    }

    static boolean isPublic(InetAddress address) {
        if (address.isAnyLocalAddress() || address.isLoopbackAddress() || address.isLinkLocalAddress()
                || address.isSiteLocalAddress() || address.isMulticastAddress()) {
            return false;
        }
        byte[] bytes = address.getAddress();
        if (address instanceof Inet4Address) {
            int value = (bytes[0] & 0xff) << 24 | (bytes[1] & 0xff) << 16 | (bytes[2] & 0xff) << 8 | bytes[3] & 0xff;
            return CLOSED_V4.stream().noneMatch(range -> (value ^ range[0]) >>> (32 - range[1]) == 0);
        }
        // 지금 인터넷에 나눠 준 IPv6는 2000::/3뿐이다. 2002::/16(6to4)과 2001::/23은 다른 주소를 감싸거나 특별히 쓴다.
        int first = (bytes[0] & 0xff) << 8 | bytes[1] & 0xff;
        return first >>> 13 == 1 && first != 0x2002 && !(first == 0x2001 && (bytes[2] & 0xfe) == 0);
    }
}

package tieout.company;

import java.text.Normalizer;
import java.util.Locale;
import java.util.regex.Pattern;

/** 회사 이름을 비교하는 방법. */
final class Names {

    private static final Pattern IGNORED = Pattern.compile("[\\s.·-]|\\(주\\)|주식회사");

    /** a부터 z까지 한글로 읽은 소리. LG전자와 엘지전자를 같은 이름으로 본다. */
    private static final String[] LETTERS = {"에이", "비", "씨", "디", "이", "에프", "지", "에이치", "아이", "제이",
        "케이", "엘", "엠", "엔", "오", "피", "큐", "알", "에스", "티", "유", "브이", "더블유", "엑스", "와이", "제트"};

    private Names() {
    }

    /** 대소문자, 띄어쓰기, 점과 붙임표, 전각 문자, 법인 형태의 차이를 없앤다. NFKC는 ㈜를 (주)로 바꾼다. */
    static String plain(String name) {
        String text = Normalizer.normalize(name, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        return IGNORED.matcher(text).replaceAll("");
    }

    /** plain을 거친 이름의 영문자를 소리로 바꾼다. */
    static String spoken(String plain) {
        StringBuilder spoken = new StringBuilder();
        for (char letter : plain.toCharArray()) {
            if (letter >= 'a' && letter <= 'z') {
                spoken.append(LETTERS[letter - 'a']);
            } else {
                spoken.append(letter == '&' ? "앤" : letter);
            }
        }
        return spoken.toString();
    }

    /** 한글을 자모로 푼다. '저'와 '자'가 글자 하나가 아니라 모음 하나만 다르게 된다. */
    static String jamo(String spoken) {
        return Normalizer.normalize(spoken, Normalizer.Form.NFD);
    }

    /** 고치고, 넣고, 빼야 하는 자모의 수. most를 넘으면 most + 1이다. */
    static int distance(String one, String other, int most) {
        if (Math.abs(one.length() - other.length()) > most) {
            return most + 1;
        }
        int[] above = new int[other.length() + 1];
        for (int j = 0; j <= other.length(); j++) {
            above[j] = j;
        }
        for (int i = 1; i <= one.length(); i++) {
            int[] row = new int[other.length() + 1];
            row[0] = i;
            int least = i;
            for (int j = 1; j <= other.length(); j++) {
                int changed = above[j - 1] + (one.charAt(i - 1) == other.charAt(j - 1) ? 0 : 1);
                row[j] = Math.min(changed, Math.min(above[j], row[j - 1]) + 1);
                least = Math.min(least, row[j]);
            }
            if (least > most) {
                return most + 1;
            }
            above = row;
        }
        return Math.min(above[other.length()], most + 1);
    }
}

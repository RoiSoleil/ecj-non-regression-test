import java.net.URL;
import java.net.URLClassLoader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public class VerifyClasses {
    public static void main(String[] args) throws Exception {
        Map<String, List<String>> byClassPath = new LinkedHashMap<>();
        for (String line : Files.readAllLines(Path.of(args[0]))) {
            int tab = line.indexOf('\t');
            byClassPath.computeIfAbsent(line.substring(tab + 1), key -> new ArrayList<>()).add(line.substring(0, tab));
        }
        for (Map.Entry<String, List<String>> entry : byClassPath.entrySet()) {
            List<URL> urls = new ArrayList<>();
            for (String element : entry.getKey().split(":")) {
                if (!element.isEmpty()) {
                    urls.add(Path.of(element).toUri().toURL());
                }
            }
            try (URLClassLoader loader = new URLClassLoader(urls.toArray(URL[]::new), ClassLoader.getPlatformClassLoader())) {
                for (String name : entry.getValue()) {
                    System.out.println(name + "\t" + verify(name, loader));
                }
            }
        }
    }

    private static String verify(String name, ClassLoader loader) {
        try {
            Class<?> type = Class.forName(name, false, loader);
            if (type.getClassLoader() != loader) {
                return "not loaded: another class loader has it";
            }
            type.getDeclaredMethods();
            return "verified";
        } catch (VerifyError | ClassFormatError | IncompatibleClassChangeError e) {
            return "rejected: " + e.getClass().getSimpleName() + " " + String.valueOf(e.getMessage()).lines().findFirst().orElse("");
        } catch (Throwable e) {
            return "not loaded: " + e.getClass().getSimpleName();
        }
    }
}

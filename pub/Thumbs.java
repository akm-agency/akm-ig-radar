// GitHub ubuntu-24.04 includes the JDK. No network or third-party image dependencies.
import java.awt.image.BufferedImage;
import java.io.*;
import javax.imageio.ImageIO;
import javax.imageio.ImageReader;
import javax.imageio.stream.ImageInputStream;

class Thumbs {
    public static void main(String[] args) throws Exception {
        ImageIO.setUseCache(false);
        DataInputStream in = new DataInputStream(System.in);
        BufferedOutputStream out = new BufferedOutputStream(System.out);
        for (int n = in.readInt(); n > 0; --n) {
            int length = in.readInt();
            if (length <= 0 || length > 10000000) throw new IOException();
            try (ImageInputStream src = ImageIO.createImageInputStream(
                    new ByteArrayInputStream(in.readNBytes(length)))) {
                ImageReader reader = ImageIO.getImageReaders(src).next();
                try {
                    reader.setInput(src, true, true);
                    if ((long)reader.getWidth(0) * reader.getHeight(0) > 25000000) throw new IOException();
                    BufferedImage pic = reader.read(0);
                    int w = pic.getWidth(), h = pic.getHeight();
                    if (w < 80 || h < 100) throw new IOException();
                    for (int y=0; y<50; y++) for (int x=0; x<40; x++) {
                        long sum=0;
                        for (int j=0; j<8; j++) for (int i=0; i<8; i++) {
                            int rgb=pic.getRGB((x*16+i*2+1)*w/640, (y*16+j*2+1)*h/800);
                            sum += 77*((rgb>>16)&255)+150*((rgb>>8)&255)+29*(rgb&255);
                        }
                        out.write((int)(sum/16384));
                    }
                } finally { reader.dispose(); }
            }
        }
        out.flush();
    }
}

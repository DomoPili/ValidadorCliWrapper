import com.itextpdf.kernel.pdf.PdfDocument;
import com.itextpdf.kernel.pdf.PdfReader;
import com.itextpdf.signatures.SignatureUtil;
import ec.gob.firmadigital.libreria.certificate.to.Certificado;
import ec.gob.firmadigital.libreria.certificate.to.DatosUsuario;
import ec.gob.firmadigital.libreria.certificate.to.Documento;
import ec.gob.firmadigital.libreria.sign.SignInfo;
import ec.gob.firmadigital.libreria.sign.pdf.BasePdfSigner;
import ec.gob.firmadigital.libreria.utils.BouncyCastleUtils;
import ec.gob.firmadigital.libreria.utils.CheckPDF;
import ec.gob.firmadigital.libreria.utils.Utils;
import ec.gob.firmadigital.libreria.utils.UtilsCrlOcsp;

import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.cert.X509Certificate;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Puente con la libreria oficial de FirmaEC (5.x).
 *
 * Lee por stdin una ruta de archivo por linea (UTF-8) y responde por stdout una linea JSON por
 * cada ruta. La validez de cada firma se calcula con las mismas funciones que usa la aplicacion
 * FirmaEC (Utils.pdfToDocumento / verificarDocumento).
 */
public class ValidadorCliWrapper {

    /** Estado de revocacion por certificado, para no consultar la red por cada documento. */
    private static final Map<String, String[]> REVOCACION = new ConcurrentHashMap<>();

    /** Firmantes del PDF en proceso, para consultar su revocacion. */
    private static final ThreadLocal<List<SignInfo>> FIRMANTES_ACTUALES = new ThreadLocal<>();

    public static void main(String[] args) throws Exception {
        PrintStream salida = new PrintStream(System.out, true, "UTF-8");
        // La libreria escribe mensajes propios en stdout; se desvian para no romper el JSON.
        System.setOut(System.err);
        Logger.getLogger("").setLevel(Level.OFF);
        BouncyCastleUtils.initializeBouncyCastle();

        BufferedReader entrada = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        String linea;
        while ((linea = entrada.readLine()) != null) {
            if (linea.isBlank()) {
                continue;
            }
            salida.println(procesar(new File(linea)));
        }
    }

    private static String procesar(File archivo) {
        FIRMANTES_ACTUALES.remove();
        try {
            String nombre = archivo.getName().toLowerCase(Locale.ROOT);
            if (!archivo.isFile()) {
                return error("Archivo no encontrado");
            }
            if (nombre.endsWith(".pdf")) {
                return procesarPdf(archivo);
            }
            if (nombre.endsWith(".xml")) {
                return json(Utils.verificarDocumento(archivo, null), null);
            }
            return error("Formato no soportado (use .pdf o .xml)");
        } catch (Throwable e) {
            return error(e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private static String procesarPdf(File archivo) throws Exception {
        List<SignInfo> firmantes;
        String alerta = null;
        try {
            firmantes = new BasePdfSigner().getSigners(Files.readAllBytes(archivo.toPath()));
        } catch (Exception e) {
            return error("No se pudo leer el PDF: " + e.getMessage());
        }
        if (firmantes == null || firmantes.isEmpty()) {
            int campos = camposFirmados(archivo);
            if (campos > 0) {
                // FirmaEC omite las firmas que no logra leer: no es lo mismo que un PDF sin firmar.
                return "{\"error\":null,\"firma_ilegible\":true,\"firmas\":[],\"mensaje\":"
                    + jsonStr("El PDF tiene " + campos + " firma(s) digital(es) dañada(s) o ilegible(s) para FirmaEC")
                    + "}";
            }
            return json(new Documento(false, false, new ArrayList<>(), "Documento sin firmas"), null);
        }
        try (PdfReader lector = new PdfReader(archivo); PdfDocument pdf = new PdfDocument(lector)) {
            alerta = CheckPDF.checkPDF(pdf);
        } catch (Exception e) {
            alerta = null;
        }
        FIRMANTES_ACTUALES.set(firmantes);
        try {
            return json(Utils.pdfToDocumento(archivo), alerta);
        } catch (Exception e) {
            // Tipicamente: entidad certificadora no reconocida por FirmaEC.
            return sinVerificar(firmantes, e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private static int camposFirmados(File archivo) {
        try (PdfReader lector = new PdfReader(archivo); PdfDocument pdf = new PdfDocument(lector)) {
            return new SignatureUtil(pdf).getSignatureNames().size();
        } catch (Exception e) {
            return 0;
        }
    }

    /** {estado, fecha_revocacion}: NO_REVOCADO, REVOCADO o NO_VERIFICADA. */
    private static String[] revocacion(X509Certificate cert) {
        String clave = cert.getIssuerX500Principal().getName() + "#" + cert.getSerialNumber();
        String[] previo = REVOCACION.get(clave);
        if (previo != null) {
            return previo;
        }
        String[] estado;
        try {
            String fecha = UtilsCrlOcsp.validarCertificado(cert, null);
            estado = fecha == null
                ? new String[] {"NO_REVOCADO", null}
                : new String[] {"REVOCADO", fecha};
            REVOCACION.put(clave, estado);
        } catch (Exception e) {
            estado = new String[] {"NO_VERIFICADA", null};
        }
        return estado;
    }

    private static String json(Documento doc, String alerta) throws Exception {
        StringBuilder sb = new StringBuilder("{");
        campo(sb, "error", (String) null);
        campo(sb, "mensaje", doc.getError());
        campo(sb, "alerta_seguridad", alerta);
        campo(sb, "firmas_validas", doc.getSignValidate());
        campo(sb, "documento_integro", doc.getDocValidate());
        sb.append("\"firmas\":[");
        List<Certificado> certs = doc.getCertificados();
        if (certs != null) {
            for (int i = 0; i < certs.size(); i++) {
                if (i > 0) {
                    sb.append(',');
                }
                Certificado c = certs.get(i);
                DatosUsuario u = c.getDatosUsuario() != null ? c.getDatosUsuario() : new DatosUsuario();
                sb.append('{');
                campo(sb, "cedula", u.getCedula());
                campo(sb, "nombre", nombreCompleto(u, c.getIssuedTo()));
                campo(sb, "cargo", u.getCargo());
                campo(sb, "institucion", u.getInstitucion());
                campo(sb, "ruc", u.getRuc());
                campo(sb, "razon_social", u.getRazonSocial());
                campo(sb, "tipo_certificado", u.getTipoCertificado());
                campo(sb, "entidad_certificadora", c.getIssuedBy());
                campo(sb, "serial", c.getSerial());
                campo(sb, "razon", c.getDocReason());
                campo(sb, "localizacion", c.getDocLocation());
                campo(sb, "fecha_firma", fecha(c.getSignGenerated()));
                campo(sb, "valido_desde", fecha(c.getValidFrom()));
                campo(sb, "valido_hasta", fecha(c.getValidTo()));
                campo(sb, "fecha_revocacion", fecha(c.getRevocated()));
                campo(sb, "sello_tiempo", fecha(c.getDocTimeStamp()));
                campo(sb, "sello_tiempo_emisor", c.getDocTimeStampIssuedBy());
                campo(sb, "uso_certificado", c.getKeyUsages());
                campo(sb, "integridad_firma", c.getSignVerify());
                campo(sb, "vigente_al_firmar", c.getCertificateValidated());
                campo(sb, "certificado_reconocido", u.isCertificadoDigitalValido());
                sb.setLength(sb.length() - 1);
                sb.append('}');
            }
        }
        sb.append("],\"revocacion\":{");
        campoRevocacion(sb);
        sb.append("}}");
        return sb.toString();
    }

    /** Estado de la consulta de revocacion, indexado por serial. */
    private static void campoRevocacion(StringBuilder sb) {
        List<SignInfo> firmantes = FIRMANTES_ACTUALES.get();
        if (firmantes == null) {
            return;
        }
        boolean primero = true;
        for (SignInfo f : firmantes) {
            X509Certificate cert = f.getCerts()[0];
            String[] estado = revocacion(cert);
            if (!primero) {
                sb.append(',');
            }
            primero = false;
            sb.append(jsonStr(cert.getSerialNumber().toString())).append(":[")
              .append(jsonStr(estado[0])).append(',').append(jsonStr(estado[1])).append(']');
        }
    }

    private static String sinVerificar(List<SignInfo> firmantes, String motivo) {
        StringBuilder sb = new StringBuilder("{");
        campo(sb, "error", (String) null);
        campo(sb, "mensaje", "FirmaEC no pudo verificar las firmas: " + motivo);
        campo(sb, "alerta_seguridad", (String) null);
        campo(sb, "firmas_validas", false);
        campo(sb, "documento_integro", (Boolean) null);
        sb.append("\"firmas\":[");
        for (int i = 0; i < firmantes.size(); i++) {
            if (i > 0) {
                sb.append(',');
            }
            SignInfo f = firmantes.get(i);
            X509Certificate cert = f.getCerts()[0];
            sb.append('{');
            campo(sb, "nombre", Utils.getCN(cert));
            campo(sb, "entidad_certificadora", Utils.getCN(cert.getIssuerX500Principal().getName()));
            campo(sb, "serial", cert.getSerialNumber().toString());
            campo(sb, "fecha_firma", fecha(f.getSigningTime()));
            campo(sb, "valido_desde", fecha(cert.getNotBefore()));
            campo(sb, "valido_hasta", fecha(cert.getNotAfter()));
            campo(sb, "certificado_reconocido", false);
            sb.setLength(sb.length() - 1);
            sb.append('}');
        }
        sb.append("],\"revocacion\":{}}");
        return sb.toString();
    }

    private static String error(String mensaje) {
        return "{\"error\":" + jsonStr(mensaje) + "}";
    }

    private static String nombreCompleto(DatosUsuario u, String alternativo) {
        String nombre = ((u.getNombre() == null ? "" : u.getNombre()) + " "
            + (u.getApellido() == null ? "" : u.getApellido())).trim();
        if (!nombre.isEmpty()) {
            return nombre;
        }
        return u.getCommonName() != null ? u.getCommonName() : alternativo;
    }

    private static String fecha(Calendar c) {
        return c == null ? null : fecha(c.getTime());
    }

    /** Hora local del equipo, igual que la muestra la aplicacion FirmaEC. */
    private static String fecha(Date d) {
        return d == null ? null : new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.ROOT).format(d);
    }

    private static void campo(StringBuilder sb, String clave, String valor) {
        sb.append(jsonStr(clave)).append(':').append(jsonStr(valor)).append(',');
    }

    private static void campo(StringBuilder sb, String clave, Boolean valor) {
        sb.append(jsonStr(clave)).append(':').append(valor).append(',');
    }

    private static String jsonStr(String valor) {
        if (valor == null) {
            return "null";
        }
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < valor.length(); i++) {
            char ch = valor.charAt(i);
            if (ch == '"' || ch == '\\') {
                sb.append('\\').append(ch);
            } else if (ch < 0x20) {
                sb.append(String.format("\\u%04x", (int) ch));
            } else {
                sb.append(ch);
            }
        }
        return sb.append('"').toString();
    }
}

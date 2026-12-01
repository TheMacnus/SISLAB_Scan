# Diagnóstico de vulnerabilidades

## Inicio de sesión local

En el equipo donde está instalado Python 3.15.2 con uv, abre MySQL en XAMPP y ejecuta `.\iniciar.cmd` desde PowerShell. El lanzador usa el intérprete instalado y las dependencias locales de esta carpeta.

### Ejecución con otra instalación de Python

1. Inicia el módulo **MySQL** en el panel de XAMPP.
2. Desde esta carpeta, ejecuta con Python 3.10 o superior y Tkinter instalado:

   ```powershell
   python -m pip install -r requirements.txt
   python main.py
   ```

3. Si la base está vacía, crea el administrador desde la consola privada del servidor con `.\iniciar.cmd --crear-admin`. Las cuentas existentes se conservan.

Al abrirse, la aplicación se conecta a la base local, crea `diagnostico_vuln` si falta y comprueba las tablas de esta etapa. La tabla `usuarios` se crea cuando falta. Las cuentas existentes se conservan al reiniciar.

La conexión usa `127.0.0.1:3306`, el usuario de MySQL `root` y la contraseña vacía como valores predeterminados para XAMPP local. La configuración se puede sobrescribir con las variables de entorno `DIAGNOSTICO_DB_HOST`, `DIAGNOSTICO_DB_PORT`, `DIAGNOSTICO_DB_USER` y `DIAGNOSTICO_DB_PASSWORD`. La cuenta de MySQL necesita permisos de creación y migración del esquema, así como de consulta, inserción y actualización sobre `diagnostico_vuln`.

## Usuarios y roles

Al abrir la aplicación se actualiza el esquema existente. En **Gestionar usuarios y roles**, el administrador puede crear cuentas, asignarles un rol y cambiar su estado. Una cuenta inactiva conserva su nombre y su historial y pierde el acceso. Debe quedar al menos un administrador activo.

Los roles iniciales **Administrador** y **Operador** tienen nombres reservados. Se pueden crear y renombrar roles adicionales. La gestión queda reservada al rol Administrador.

La tabla `auditoria` registra quién hizo cada cambio y cuándo. Los cambios rechazados y los errores operativos se registran en `incidentes.log`.

## Diagnóstico de red

1. Con MySQL de XAMPP iniciado, ejecuta `.\iniciar.cmd` e inicia sesión.
2. Abre **Diagnóstico de red**. **Redes y dispositivos** muestra las interfaces IPv4 activas de Windows, la red de cada interfaz y las direcciones IP y MAC de los vecinos presentes en la caché ARP. **Actualizar inventario** vuelve a consultar Windows y guarda los vecinos en la base.

   Como administrador, selecciona un adaptador y usa **Buscar dispositivos con Nmap** para descubrir qué equipos responden por ARP en esa red Ethernet local. En redes más grandes que una /24, la búsqueda cubre la /24 que contiene la IP del equipo. Activa **Usar IP seleccionada** sobre un resultado para pasar al diagnóstico individual.
3. Usa una IP de la lista o escribe una IPv4 en **Escaneos e historial**. **Escanear con RoE** realiza el reconocimiento pasivo, la consulta DNS, dos revisiones de los 65 535 puertos TCP y una revisión de los 1 000 puertos UDP más comunes. Nmap usa `-sV` con su intensidad estándar para identificar servicios y versiones. La fase de sistema operativo siempre intenta obtener la huella con `-O`. TCP SYN, UDP y SO pueden requerir permisos de Npcap. Si una etapa falla, se registra el error y se conservan las demás.
4. En **Escaneos e historial**, usa **Ver todos** para consultar todas las IP o **Buscar historial** para filtrar por una IPv4. Abre un resultado con doble clic o con **Ver resultados**. **Generar informe HTML** guarda un informe listo para abrir o imprimir. **Exportar evidencias** guarda en un ZIP el XML de las etapas disponibles.

La pestaña **Progreso de Nmap** muestra la ruta y versión del ejecutable, las fases, los puertos que Nmap informa durante el proceso y las estadísticas periódicas mientras escanea. **Verificar Nmap** ejecuta una comprobación de la versión sin escanear. La aplicación busca el ejecutable en el `PATH` y en las carpetas habituales de instalación.

El diagnóstico ejecuta **Conexión TCP** (`-sT`) y **SYN con Npcap** (`-sS`) como etapas separadas. **Comparación TCP** conserva lo observado por cada método. Un puerto confirmado por al menos una etapa se cuenta una vez. Los resultados UDP indeterminados se muestran por separado. Cada etapa conserva su XML.

Una conexión por USB aparece como interfaz si Windows la reconoce como red (por ejemplo, Ethernet por USB o anclaje USB) y le asigna una IPv4. Para obtener la IP y MAC del equipo remoto, Windows o Nmap deben observarlo en el enlace. Un dispositivo que solo ofrece almacenamiento USB carece de una interfaz de red en esa conexión.

Cada escaneo guarda su red, IP local, fecha UTC, usuario, MAC cuando está disponible, puertos y sus estados, servicios, versiones, estimaciones de SO y el XML de cada etapa. Los puertos `open|filtered` reflejan un resultado indeterminado. DHCP puede asignar una misma IP a equipos distintos. Compara la red y MAC registradas cuando revises el historial.

**Solo pasivo** guarda la MAC que ya esté en la caché ARP y los nombres que la caché DNS local asocie con la IPv4 seleccionada. Este modo no ejecuta Nmap ni envía consultas DNS. **Diagnóstico completo** registra primero esas mismas observaciones y después consulta el registro PTR mediante el DNS configurado en Windows, antes de iniciar TCP, UDP y SO. El informe HTML y el archivo `reconocimiento.json` del ZIP distinguen ambas fuentes.

## Inventario y alcance autorizado

1. Desde una cuenta de administrador, abre **Inventario y alcance autorizado** y pulsa **Registrar activo**. El código se genera automáticamente. Selecciona un usuario responsable si ya lo conoces y completa el tipo, la dependencia y la criticidad. Los operadores pueden consultar **Mis activos** en el portal.
2. Pulsa **Registrar RoE**, indica la sede y la referencia del documento firmado, y selecciona los activos que se incluyen. El RoE recibe un código automático y aparece en **RoE por sede**. Después, en cada activo pulsa **Registrar autorización**, selecciona el RoE correspondiente y registra la IPv4, la subred CIDR, el aprobador, la vigencia y los métodos. Los límites, URL o ventanas del documento pueden anotarse en el campo de límites.
3. Marca **Nmap y PTR** solamente si el RoE permite el perfil completo descrito arriba. La aplicación comprueba la IP, la subred, las fechas, el estado del activo y el método. Los límites escritos y las ventanas por horas se consultan en el RoE.
4. Registra una nueva autorización si cambia la IP o la vigencia. Usa **Revocar autorización** para retirar un permiso y **Historial por activo** para consultar sus escaneos a través de distintas IP.

El registro de métodos distingue Nessus sin credenciales, Nessus autenticado de solo lectura, Greenbone sin credenciales, OWASP ZAP DAST y Wireshark. Esos métodos se documentan en el RoE del activo. Esta pantalla ejecuta el diagnóstico de Nmap y DNS desde el módulo de red. Las credenciales y el documento firmado se gestionan por el canal establecido en el RoE.

Los escaneos previos conservan su historial por IP. Los nuevos diagnósticos quedan asociados al activo y al RoE de la autorización vigente. El modo pasivo se vincula cuando encuentra una autorización vigente para esa IP y subred.

La columna **Diagnóstico** se calcula a partir del último diagnóstico activo o XML importado vinculado al equipo. Muestra **Pendiente**, **Diagnosticado**, **Parcial** o **Sin respuesta**. **Vigencia** sigue mostrando si el activo está vigente o inactivo. Para que el portal use los cambios de esquema, reinícialo después de ejecutar `.\iniciar.cmd --preparar-portal`.

Los activos nuevos requieren una IPv4. Puedes completar este dato en los activos anteriores desde **Editar activo**. **Registrar autorización** propone la IPv4 del inventario. En **Autorizaciones por IP**, usa **Buscar IP** con una dirección completa o un prefijo terminado en punto, como `192.168.1.`, para consultar las coincidencias de todos los activos. Cambiar la IPv4 del inventario conserva las autorizaciones que ya estaban registradas.

Para validar el programa en un entorno propio, los administradores pueden usar **Escanear prueba local** en **Escaneos por IP**. Este modo admite una sola IPv4 privada o de enlace local en una red directamente conectada, sin exigir un RoE registrado. El historial por IP y el informe etiquetan esas ejecuciones como pruebas. **Escanear con RoE** aplica el alcance registrado.

## Panel de diagnóstico

Desde la pantalla posterior al inicio de sesión, abre **Panel de diagnóstico**. El panel reúne los dispositivos observados, el catálogo de activos, los diagnósticos guardados y los puertos confirmados como abiertos en el último diagnóstico activo de cada IP y subred. Un reconocimiento pasivo posterior conserva la vista de los puertos del último diagnóstico activo.

Usa **Filtrar filas** para buscar por IP, MAC, subred, código de activo, servicio o resultado. Con doble clic sobre un dispositivo o activo puedes consultar su historial en la pestaña **Diagnósticos**. **Actualizar** vuelve a consultar MariaDB.

En **Panel de diagnóstico → Wireshark**, selecciona **Importar captura** para abrir un archivo PCAP, PCAPNG o CAP de hasta 25 MiB. Instala Wireshark con TShark. El programa guarda el nombre del archivo, los totales y los recuentos por protocolo, además de las 25 IP más frecuentes. **Ver resumen** muestra los indicadores HTTP, FTP o Telnet que identificó TShark. Conserva el archivo original por separado como evidencia.

## Clasificación y auditoría

En **Hallazgos de vulnerabilidades**, elige un activo y registra su evidencia, estado de verificación y puntaje CVSS v3.1 cuando esté disponible. La aplicación asigna la severidad según el puntaje. Si eliges una severidad manual o vuelves de manual a automática, indica el motivo. Sin puntaje, la clasificación automática es **Sin evaluar**.

**Auditoría de actividad** está disponible para administradores. Permite buscar eventos por usuario, acción o ID. Los cambios de hallazgos e inventario registran los valores anteriores y nuevos. La auditoría también registra cambios de usuarios, roles y autorizaciones, accesos correctos, diagnósticos guardados, importaciones de capturas y exportaciones realizadas desde la aplicación. Los errores operativos se guardan en `incidentes.log`.

## Compartir el portal en la red local

### Arranque desde una sola consola

1. Inicia MySQL en XAMPP. Conserva el acceso a MariaDB en `127.0.0.1` para que los usuarios entren por el portal. Si la base está vacía, crea primero el administrador con `.\iniciar.cmd --crear-admin`.
2. Ejecuta una vez `.\iniciar.cmd --preparar-portal` desde la consola del equipo servidor, con tu cuenta local de MariaDB que administra la base. El comando crea la cuenta limitada del portal si falta. Guarda la contraseña que elijas. Si esa cuenta ya existe, conserva su contraseña actual.
3. Si faltan los requisitos del portal, instálalos con el comando de la configuración manual que aparece abajo. Coloca `caddy.exe` en el PATH o en `.venv/tools/caddy.exe`.
4. Ejecuta `.\iniciar.cmd --compartir` e ingresa la contraseña de la cuenta de servicio. El lanzador elige o te permite seleccionar una IPv4 privada del equipo, inicia ambos procesos y comprueba el acceso HTTPS. Copia el enlace que termina en `/ingresar`. Mantén abierta esa consola.

En el firewall del servidor, permite TCP 8443 únicamente desde los equipos que necesitan el portal. Comparte el enlace y las cuentas individuales creadas en **Gestionar usuarios y roles**.

En cada equipo Windows, verifica la huella SHA-256 del certificado raíz público indicado por el lanzador con el administrador. Abre ese archivo y pulsa **Instalar certificado → Usuario actual → Entidades de certificación raíz de confianza**. Si la organización administra los certificados, solicita a TI que distribuya la raíz verificada. Esta configuración se hace una sola vez por equipo mientras se conserve la misma autoridad certificadora. Después, los usuarios solo abren el enlace y escriben su usuario y contraseña.

### Acceso desde otras redes con Tailscale

En el servidor, inicia sesión en Tailscale. En una terminal de Windows como administrador ejecuta una sola vez `tailscale serve --bg 8080` y confirma HTTPS si Tailscale lo solicita. Inicia MySQL y ejecuta `.\iniciar.cmd --compartir-vpn`. El lanzador detecta el nombre del servidor en Tailscale y muestra la URL de ingreso. Los operadores se conectan a la red privada con su propia cuenta de Tailscale y entran al portal con su cuenta de la aplicación.

### Configuración manual con Caddy

Si al compartir aparece el error de MariaDB `1045`, ejecuta `.\iniciar.cmd --restablecer-clave-portal` con la cuenta local que administra MariaDB. Elige una contraseña nueva para la cuenta de servicio y úsala al ejecutar `.\iniciar.cmd --compartir`.

El portal comparte los dispositivos, el inventario, el historial, los informes, el resumen de capturas y el registro de hallazgos. Los usuarios reciben una URL HTTPS y sus cuentas individuales. En el equipo servidor sigues usando Tkinter para ejecutar diagnósticos, importar capturas y administrar cuentas, RoE y auditoría.

1. En tu equipo, inicia MySQL en XAMPP. Mantén MariaDB accesible desde el propio equipo únicamente. En la sección `[mysqld]` de `my.ini` puedes configurar `bind-address=127.0.0.1` y reiniciar MySQL. Abre la aplicación local una vez para actualizar el esquema. En MariaDB, como administrador de la base, crea una cuenta exclusiva para el portal. Sustituye la contraseña del ejemplo por una propia.

   ```sql
   CREATE USER 'diagnostico_portal'@'127.0.0.1' IDENTIFIED BY 'REEMPLAZA_ESTA_CONTRASEÑA';
   GRANT SELECT ON diagnostico_vuln.* TO 'diagnostico_portal'@'127.0.0.1';
   GRANT INSERT, UPDATE ON diagnostico_vuln.hallazgos TO 'diagnostico_portal'@'127.0.0.1';
   GRANT INSERT ON diagnostico_vuln.auditoria TO 'diagnostico_portal'@'127.0.0.1';
   ```
2. Si ya tienes un administrador, úsalo en la aplicación local. Si la base está vacía, ejecuta `.\iniciar.cmd --crear-admin` en PowerShell. Crea una cuenta por persona desde **Gestionar usuarios y roles**.
3. Instala los requisitos de servidor. En esta instalación de uv puedes ejecutar:

   ```powershell
   $interprete = "$env:APPDATA\uv\python\cpython-3.15.2-windows-x86_64-none\python.exe"
   uv pip install --python $interprete --target .venv/Lib/site-packages -r requirements-servidor.txt
   ```

4. Consulta tu IPv4 privada con `ipconfig`. En una consola del servidor configura la dirección y arranca el portal. Sustituye la IP de ejemplo por la real.

   ```powershell
   $env:DIAGNOSTICO_PORTAL_ORIGEN = 'https://192.168.1.20'
   $env:DIAGNOSTICO_DB_USER = 'diagnostico_portal'
   $env:DIAGNOSTICO_DB_PASSWORD = Read-Host 'Contraseña de MariaDB del portal' -MaskInput
   .\iniciar.cmd --servidor
   ```

5. Instala Caddy y copia `Caddyfile.ejemplo` como `Caddyfile`. Cambia las dos apariciones de la IP de ejemplo por la del servidor. En otra consola ejecuta `caddy run --config Caddyfile --adapter caddyfile`. Caddy publica HTTPS y conecta con el portal en `127.0.0.1:8080`. En el firewall permite TCP 443 solamente desde los equipos o la subred que usarán la aplicación.
6. Si usas el certificado interno de Caddy, distribuye su certificado raíz público previamente verificado para que los equipos confíen en esa autoridad. En cada equipo abre la URL del paso 4 y comprueba que el navegador valide el certificado. La clave privada de la CA permanece en el servidor.

Los usuarios pueden ingresar mientras el equipo servidor, MySQL, el portal y Caddy estén encendidos. Haz copias de seguridad de `diagnostico_vuln` desde el servidor.

### Panel y solicitudes de diagnóstico

Tras actualizar la aplicación, detén el portal, ejecuta `.\iniciar.cmd --preparar-portal` para crear la tabla de solicitudes y otorgar los permisos correspondientes, y vuelve a iniciar `.\iniciar.cmd --compartir`. La cuenta del portal conserva su contraseña. Si configuraste los permisos manualmente, concede también `INSERT, UPDATE` sobre `diagnostico_vuln.solicitudes_diagnostico`.

El **Panel** web filtra por activo, resultado y fechas UTC. Muestra la cobertura de activos vigentes con registros, la proporción de diagnósticos completados y la media y mediana de puertos abiertos entre diagnósticos completados. Cada fórmula aparece debajo del gráfico de resultados.

1. En **Solicitudes**, el operador elige un activo vigente y describe qué necesita revisar. Puede consultar sus propias solicitudes.
2. Un administrador revisa la solicitud y selecciona un RoE vigente que autorice Nmap y PTR. También puede rechazarla indicando el motivo.
3. Un administrador ejecuta el diagnóstico desde Tkinter con **Escanear con RoE**. Luego vuelve a la solicitud y vincula un informe posterior a la aprobación que corresponda a ese mismo alcance.

El solicitante puede abrir el informe desde la solicitud. La auditoría identifica a quien solicitó, revisó y vinculó el informe.

**Importar diagnóstico** permite a los operadores cargar un XML de Nmap de una sola IPv4, de hasta 2 MiB. La IP y la fecha del XML deben coincidir con el RoE seleccionado. El portal guarda los puertos, servicios y estimaciones de sistema operativo disponibles, genera el informe y registra al usuario que lo importó. La entrada queda identificada como **Importado**. La preparación del portal actualiza también los permisos de esta opción.

Abre un escaneo desde **Diagnósticos** o desde el **Panel** para analizarlo. Filtra los puertos por protocolo, estado, número, servicio o versión. Desde esta vista puedes descargar el informe completo en HTML, las evidencias disponibles en ZIP o los puertos de la selección actual en CSV. El portal registra cada exportación en la auditoría.

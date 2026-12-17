// Caddy con los módulos estándar, compilado en el repo para fijar en go.mod las
// dependencias que la imagen oficial aún lleva sin corregir (ver
// docs/arquitectura/seguridad-y-secretos.md).
package main

import (
	caddycmd "github.com/caddyserver/caddy/v2/cmd"

	// Registra los módulos estándar, los mismos que trae el binario oficial.
	_ "github.com/caddyserver/caddy/v2/modules/standard"
)

func main() {
	caddycmd.Main()
}

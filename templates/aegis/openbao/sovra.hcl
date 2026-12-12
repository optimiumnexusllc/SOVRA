# AEGIS — coffre à secrets OpenBao
# Initialisation et descellement : 'sovra vault init' puis 'sovra vault unseal'
ui            = true
disable_mlock = true
api_addr      = "http://aegis-vault:8200"

storage "file" {
  path = "/openbao/file"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true   # TLS terminé par BASTION (Traefik) ; réseau interne isolé
}

telemetry {
  disable_hostname = true
}

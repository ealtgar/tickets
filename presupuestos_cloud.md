# Presupuesto de alojamiento en la nube (estimación mensual en EUR)

**Fecha de consulta:** 25/11/2026 · **Supuestos:** sistema de tickets de uso bajo, PostgreSQL, región europea, 730 h/mes, modalidad *pay-as-you-go*, sin IVA y sin coste de dominio salvo indicación expresa.

**Conversión aplicada:** tipo de cambio del BCE de 24/11/2026: `1 EUR = 1,0963 USD`, es decir `1 USD = 0,9122 EUR` [1]. Los importes publicados en USD se han convertido con ese factor y se redondean al céntimo. Los precios de Azure se han tomado directamente en EUR de la API oficial de precios de Azure para `westeurope` [12].

## Resumen comparativo

| Proveedor | Cómputo | Base de datos | Otros | Total mensual estimado |
| --- | --- | --- | --- | --- |
| **Render** | Web Service 0,5 CPU / 512 MB: **6,39 €** | Postgres 0,1 CPU / 256 MB: **5,47 €** + 1 GB: 0,27 € | — | **≈ 12,13 €** |
| **Google Cloud** | Cloud Run (por uso, nivel gratuito): **0–2 €** | Cloud SQL `db-f1-micro`: **6,99 €** + SSD 10 GiB: 1,55 € | — | **≈ 8,50–10,50 €** |
| **AWS** | EC2 `t4g.micro`: **6,13 €** + EBS 20 GB: ≈1,61 € + IPv4 pública: 3,33 € | RDS `db.t4g.micro`: **10,65 €** + 20 GB: ≈2,10 € | — | **≈ 23,80 €** |
| **Azure** | App Service B1 Linux: **11,83 €** | PostgreSQL Flexible Server `B1ms`: **13,07 €** + 20 GB: 2,46 € | — | **≈ 27,35 €** |

> Nota: el nivel gratuito de Cloud Run absorbe el tráfico bajo (240.000 vCPU-s y 450.000 GiB-s/mes, 2 M peticiones), por lo que la parte de cómputo de GCP puede ser 0 €; el rango de 0–2 € cubre egress y peticiones fuera del nivel gratuito [4].

## Desglose y fórmulas

### 1. Render (PaaS)

- Web Service `0.5c-512mb`: 7,00 $ × 0,9122 = **6,39 €/mes** [2].
- Postgres `0.1c-256mb`: 6,00 $ × 0,9122 = **5,47 €/mes** [2].
- Almacenamiento adicional Postgres: 0,30 $/GB × 0,9122 = **0,27 €/GB·mes** [2].
- El plan de workspace Hobby cuesta 0 €; el plan Pro son 25 $/mes (≈22,80 €) y solo aporta funciones de equipo/red, no elimina las limitaciones de las instancias Free [2][3].
- **Corrección respecto al presupuesto anterior:** la base de datos Postgres gratuita **caduca a los 30 días** (con 14 días de gracia antes de borrarse), no a los 90; por eso se presupuesta la instancia de pago [3].

**Total Render: 6,39 + 5,47 + 0,27 = 12,13 €/mes.**

### 2. Google Cloud Platform

- Cloud Run: facturación por vCPU-s y GiB-s con nivel gratuito mensual; para el volumen previsto, **0–2 €/mes** [4].
- Cloud SQL PostgreSQL `db-f1-micro`: 0,0105 $/h × 730 h × 0,9122 = **6,99 €/mes** [5]. Es un tipo *shared-core*, **sin cobertura de SLA** [5].
- SSD: 0,000232877 $/GiB·h × 10 GiB × 730 h × 0,9122 = **1,55 €/mes** [5].
- Si se quiere SLA y más RAM, `db-g1-small` cuesta 0,035 $/h (≈23,30 €/mes) [5].

**Total GCP: ≈ 8,50–10,50 €/mes.** GCP permite facturar en EUR; los precios exactos en la moneda elegida se publican en *Cloud Platform SKUs* [4][5].

### 3. AWS

- EC2 `t4g.micro` Linux en `eu-west-1` (Irlanda): 0,0092 $/h × 730 h × 0,9122 = **6,13 €/mes** [6][7].
- EBS gp3 20 GB: ≈ 1,61 €/mes [19].
- Dirección IPv4 pública en uso: 0,005 $/h × 730 h × 0,9122 = **3,33 €/mes** [9]. Se puede eliminar usando solo IPv6 o un proxy inverso.
- RDS PostgreSQL `db.t4g.micro` Single-AZ: 0,016 $/h × 730 h × 0,9122 = **10,65 €/mes** [8].
- Almacenamiento RDS 20 GB: ≈ 2,10 €/mes [8].

**Total AWS: ≈ 23,80 €/mes.** Las instancias Graviton (`t4g`) siguen siendo la opción más barata; AWS ofrece además un plan todo en uno (Lightsail) y calculadora oficial para afinar la región [6][8].

### 4. Microsoft Azure

- App Service B1 Linux en `West Europe`: 0,0162 €/h × 730 h = **11,83 €/mes** [10][12].
- PostgreSQL Flexible Server `B1ms`: 0,0179 €/h × 730 h = **13,07 €/mes** [11][12].
- Almacenamiento 20 GB: 0,1229 €/GB·mes × 20 = **2,46 €/mes** [12].
- Dominio `.com` opcional a través de App Service: 11,99 $/año ≈ 10,94 €/año (**0,91 €/mes**) [10].

**Total Azure: ≈ 27,35 €/mes** (28,26 €/mes con dominio incluido).

## Seguridad y costes adicionales

- **Aislamiento de red:** VPC en AWS/Azure sin IP pública es gratuito; en Render hay redes privadas automáticas y reglas de entrada para datos [3][9].
- **Parcheo:** Cloud Run, Render y App Service delegan el parcheo del SO al proveedor; con EC2 hay que gestionar los parches [6].
- **WAF:** el coste real depende mucho del proveedor:
  - AWS WAF hasta el 31/01/2027: 5 $/web ACL + 1 $/regla + 0,60 $/millón de peticiones; un caso típico de 4 reglas y 5 M peticiones ≈ **10,95 €/mes**. Desde el 01/02/2027: 0,01 $/h por recurso protegido (7,30 $/mes ≈ **6,66 €**) + 0,60 $/millón, sin cargo por ACL/reglas [13].
  - Azure WAF con Application Gateway v2: 0,443 $/h × 730 h × 0,9122 ≈ **294,98 €/mes**, más unidades de capacidad; es mucho más caro que el presupuesto anterior de 20–30 $ [14].
  - **Cloudflare Free incluye proxy inverso, SSL, CDN y mitigación DDoS sin coste** y puede situarse delante de cualquiera de las cuatro opciones [15].
- **Capas gratuitas:** Render permite web y Postgres gratis (Postgres solo 30 días) [3]; GCP ofrece 300 $ de crédito inicial [16]; AWS cambió su Free Tier en julio de 2025 (ahora créditos de 100 $ para cuentas nuevas) [8][17]; Azure da 200 $ de crédito durante 30 días [18].

## Fuentes

1. BCE — Tipos de cambio de referencia del euro (24/11/2026, `USD = 1,0963`): https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml — https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/eurofxref-graph-usd.en.html
2. Render — Planes y precios: https://render.com/pricing
3. Render — Documentación del plan gratuito (caducidad de Postgres a 30 días): https://render.com/docs/free
4. Google Cloud — Precios de Cloud Run: https://cloud.google.com/run/pricing
5. Google Cloud — Precios de Cloud SQL (instancias y almacenamiento): https://cloud.google.com/sql/pricing
6. AWS — Precios de EC2 bajo demanda: https://aws.amazon.com/ec2/pricing/on-demand/
7. Precio regional de `t4g.micro` en `eu-west-1` (0,0092 $/h; derivado de la lista de precios pública de AWS): https://ec2calc.cloud/instances/t4g.micro — lista oficial: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/eu-west-1/index.json
8. AWS — Precios de RDS para PostgreSQL: https://aws.amazon.com/rds/postgresql/pricing/ — información general: https://aws.amazon.com/rds/pricing/
9. AWS — Precios de VPC (dirección IPv4 pública): https://aws.amazon.com/vpc/pricing/
10. Azure — Precios de App Service en Linux: https://azure.microsoft.com/en-us/pricing/details/app-service/linux/
11. Azure — Precios de Database for PostgreSQL Flexible Server: https://azure.microsoft.com/en-us/pricing/details/postgresql/flexible-server/
12. Azure — Retail Prices API (consulta en EUR, región `westeurope`): https://prices.azure.com/api/retail/prices?%24filter=serviceName%20eq%20%27Azure%20App%20Service%27%20and%20armRegionName%20eq%20%27westeurope%27%20and%20skuName%20eq%20%27B1%27&currencyCode=EUR
13. AWS — Precios de WAF (cambio de tarifas a partir del 01/02/2027): https://aws.amazon.com/waf/pricing/
14. Azure — Precios de Web Application Firewall: https://azure.microsoft.com/en-us/pricing/details/web-application-firewall/
15. Cloudflare — Plan gratuito: https://www.cloudflare.com/plans/free/
16. Google Cloud — Programa gratuito y créditos: https://cloud.google.com/free
17. AWS — Free Tier: https://aws.amazon.com/free/
18. Microsoft Azure — Servicios gratuitos y crédito de 200 $: https://azure.microsoft.com/en-us/free/
19. AWS — Precios de EBS: https://aws.amazon.com/ebs/pricing/

> Los precios son estimaciones a fecha de consulta; pueden variar por región, moneda de facturación, acuerdos comerciales e impuestos. Para una cifra contractual, usar las calculadoras oficiales: [AWS](https://calculator.aws/), [GCP](https://cloud.google.com/products/calculator) y [Azure](https://azure.microsoft.com/en-us/pricing/calculator/).

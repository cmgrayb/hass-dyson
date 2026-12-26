# Entities

## **Fan Platform**

- Primary fan control with speed adjustment (1-10)
- Night mode for quiet operation
- Real-time status updates

## **Sensors**

- **PM2.5 Sensor** - Fine particulate matter (µg/m³)
- **PM10 Sensor** - Coarse particulate matter (µg/m³)
- **WiFi RSSI** - Connection strength monitoring
- **HEPA Filter Life** - HEPA filter remaining life (%)
- **Carbon Filter Life** - Carbon filter remaining life (%)

## **Binary Sensors**

- **Connectivity** - Online/offline status
- **Filter Replacement** - Alert when any filter needs changing
- **Charging** - Battery charging status (vacuum models)
- **Individual Fault Sensors** - Dedicated sensors for supported fault types.
  A sensor is created only after the device reports its corresponding fault code;
  if a previously reported code is missing, its state is unknown, not OK.
  Depending on the device, these can include:
  - **Air Quality Sensor Fault** - AQS malfunction detection
  - **Filter Fault** - General filter issues
  - **HEPA Filter Fault** - HEPA filter specific problems
  - **Carbon Filter Fault** - Carbon filter issues
  - **Motor Fault** - Fan motor problems and stalls
  - **Temperature Sensor Fault** - Temperature monitoring issues
  - **Humidity Sensor Fault** - Humidity measurement problems
  - **Power Supply Fault** - Electrical and power issues
  - **WiFi Connection Fault** - Connectivity problems
  - **System Fault** - General device malfunctions
  - **Brush Fault** - Brush blockages and wear (vacuum models)
  - **Dustbin Fault** - Bin full/missing alerts (vacuum models)

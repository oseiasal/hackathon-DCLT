package main

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"strings"
	"time"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetricgrpc"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracegrpc"
	"go.opentelemetry.io/otel/metric"
	"go.opentelemetry.io/otel/propagation"
	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
)

type Telemetry struct {
	RequestsCounter   metric.Int64Counter
	DurationHistogram metric.Float64Histogram
	Shutdown          func(context.Context) error
}

func initTelemetry(ctx context.Context, logger *slog.Logger) (*Telemetry, error) {
	noop := &Telemetry{
		Shutdown: func(context.Context) error { return nil },
	}

	rawEndpoint := strings.TrimSpace(os.Getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))
	if rawEndpoint == "" {
		logger.Info("OpenTelemetry desativado (OTEL_EXPORTER_OTLP_ENDPOINT não definido)")
		return noop, nil
	}

	endpoint := strings.TrimPrefix(strings.TrimPrefix(rawEndpoint, "http://"), "https://")
	svcName := os.Getenv("OTEL_SERVICE_NAME")
	if svcName == "" {
		svcName = serviceName
	}
	envName := os.Getenv("ENVIRONMENT")
	if envName == "" {
		envName = "dev"
	}

	res, err := resource.New(ctx,
		resource.WithAttributes(
			attribute.String("service.name", svcName),
			attribute.String("deployment.environment", envName),
		),
	)
	if err != nil {
		return nil, err
	}

	traceExporter, err := otlptracegrpc.New(ctx,
		otlptracegrpc.WithEndpoint(endpoint),
		otlptracegrpc.WithInsecure(),
	)
	if err != nil {
		return nil, err
	}

	tp := sdktrace.NewTracerProvider(
		sdktrace.WithBatcher(traceExporter),
		sdktrace.WithResource(res),
	)
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(propagation.NewCompositeTextMapPropagator(
		propagation.TraceContext{},
		propagation.Baggage{},
	))

	metricExporter, err := otlpmetricgrpc.New(ctx,
		otlpmetricgrpc.WithEndpoint(endpoint),
		otlpmetricgrpc.WithInsecure(),
	)
	if err != nil {
		_ = tp.Shutdown(ctx)
		return nil, err
	}

	mp := sdkmetric.NewMeterProvider(
		sdkmetric.WithReader(sdkmetric.NewPeriodicReader(metricExporter, sdkmetric.WithInterval(15*time.Second))),
		sdkmetric.WithResource(res),
	)
	otel.SetMeterProvider(mp)

	meter := otel.Meter(svcName)
	reqCounter, err := meter.Int64Counter(
		"http_server_requests_total",
		metric.WithDescription("Total de requisições HTTP recebidas"),
	)
	if err != nil {
		_ = tp.Shutdown(ctx)
		_ = mp.Shutdown(ctx)
		return nil, err
	}

	durHist, err := meter.Float64Histogram(
		"http_server_request_duration_ms",
		metric.WithUnit("ms"),
		metric.WithDescription("Latência das requisições HTTP em ms"),
	)
	if err != nil {
		_ = tp.Shutdown(ctx)
		_ = mp.Shutdown(ctx)
		return nil, err
	}

	logger.Info("OpenTelemetry inicializado", "endpoint", endpoint, "service", svcName)

	return &Telemetry{
		RequestsCounter:   reqCounter,
		DurationHistogram: durHist,
		Shutdown: func(shutdownCtx context.Context) error {
			return errors.Join(tp.Shutdown(shutdownCtx), mp.Shutdown(shutdownCtx))
		},
	}, nil
}

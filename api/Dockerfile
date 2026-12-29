FROM eclipse-temurin:21-jdk AS build
WORKDIR /src
COPY gradlew settings.gradle.kts build.gradle.kts ./
COPY gradle gradle
RUN ./gradlew --no-daemon dependencies --configuration runtimeClasspath > /dev/null
COPY src src
RUN ./gradlew --no-daemon bootJar

FROM eclipse-temurin:21-jre
RUN useradd --system --no-create-home tieout
COPY --from=build /src/build/libs/api.jar /app/api.jar
USER tieout
CMD ["java", "-XX:MaxRAMPercentage=60", "-jar", "/app/api.jar"]

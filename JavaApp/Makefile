# Prerequisite variables
SOURCEDIR := src
OUTPUTDIR := build

SOURCES := $(shell find $(SOURCEDIR) -type f -name '*.java')
MODULES := $(notdir $(shell find $(SOURCEDIR) -mindepth 1 -maxdepth 1 -type d))
CLASSES := $(OUTPUTDIR)/.compiled

TARGETS := $(MODULES:%=$(OUTPUTDIR)/%.jar) $(OUTPUTDIR)/audio.jar

# Add all jars to classpath and allow compiling with private API
JCFLAGS := -cp "$(subst $() $(),:,$(wildcard $(SOURCEDIR)/*/):$(wildcard libs/*/*.jar))" -XDignore.symbol.file

all: $(TARGETS)
	
# All files at once. With a compiler for each file, which compiles everything that the file needs as well,
# several of them wrote the same class at the same time and sometimes left an empty one behind.
$(CLASSES): $(SOURCES)
	@echo "Compiling $(words $(SOURCES)) Java files"
	@mkdir -p $(OUTPUTDIR)/classes
	@$(BOOTJDK)/javac $(JCFLAGS) -d $(OUTPUTDIR)/classes $(SOURCES)
	@set -e; for class in $(SOURCES:$(SOURCEDIR)/%.java=%); do \
		mkdir -p "$(OUTPUTDIR)/$${class%/*}"; \
		cp $(OUTPUTDIR)/classes/$${class#*/}*.class "$(OUTPUTDIR)/$${class%/*}/"; \
	done
	@touch $@

$(OUTPUTDIR)/launcher.jar: $(CLASSES)
	@set -e
	@echo "Creating $@"
	@cp -r $(SOURCEDIR)/launcher/META-INF $(basename $@)/ 2>/dev/null || true
	@$(BOOTJDK)/jar -cf $@ -C $(basename $@) .

$(OUTPUTDIR)/lwjgl.jar: $(CLASSES)
	@set -e
	@echo "Creating $@"
	@mkdir -p $(OUTPUTDIR)/lwjgl_lib
	@cd $(OUTPUTDIR)/lwjgl_lib && find ../../libs/lwjgl -name 'lwjgl*.jar' -exec $(BOOTJDK)/jar -xf {} \; && rm -rf META-INF
	@cd $(OUTPUTDIR)/lwjgl_lib && $(BOOTJDK)/jar -xf "../../../lwjgl.jar" && rm -rf META-INF
	@cp -R $(OUTPUTDIR)/lwjgl/* $(OUTPUTDIR)/lwjgl_lib/
	@mkdir -p $(OUTPUTDIR)/lwjgl_lib/com/apple/ios/audio
	@cp -R $(OUTPUTDIR)/launcher/com/apple/ios/audio/*.class $(OUTPUTDIR)/lwjgl_lib/com/apple/ios/audio/
	@mkdir -p $(OUTPUTDIR)/lwjgl_lib/META-INF/services
	@cp $(SOURCEDIR)/launcher/META-INF/services/javax.sound.sampled.spi.MixerProvider $(OUTPUTDIR)/lwjgl_lib/META-INF/services/
	@$(BOOTJDK)/jar -cf $@ -C $(OUTPUTDIR)/lwjgl_lib .

# Microphone for mods. lwjgl.jar contains it as well, but Minecraft 26.3 and later runs without that one.
$(OUTPUTDIR)/audio.jar: $(CLASSES)
	@set -e
	@echo "Creating $@"
	@mkdir -p $(OUTPUTDIR)/audio/com/apple/ios/audio $(OUTPUTDIR)/audio/META-INF/services
	@cp $(OUTPUTDIR)/launcher/com/apple/ios/audio/*.class $(OUTPUTDIR)/audio/com/apple/ios/audio/
	@cp $(SOURCEDIR)/launcher/META-INF/services/javax.sound.sampled.spi.MixerProvider $(OUTPUTDIR)/audio/META-INF/services/
	@$(BOOTJDK)/jar -cf $@ -C $(OUTPUTDIR)/audio .

$(OUTPUTDIR)/patchjna_agent.jar: $(CLASSES)
	@set -e
	@mv $(basename $@)/com/sun/jna/Platform.class $(basename $@)/com/sun/jna/Platform.class.patch
	@echo "Creating $@"
	@$(BOOTJDK)/jar -cfm $@ $(SOURCEDIR)/patchjna_agent.txt -C $(basename $@) .

clean:
	rm -rf $(OUTPUTDIR)

.SUFFIXES: .java
.PHONY: all clean

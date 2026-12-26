.PHONY: check setup

# Fleet contributor builds prepare each declared component before the native checks.
ifneq ($(or $(ORG_E2E_RUNNER),$(shell command -v org-e2e)),)
check: setup
endif

check:
	python3 tests/vm/selftest.py
	bash tests/vm/process-guard-test.sh
	bash tests/vm/qemu-graphics-test.sh
	tests/flavorings-pkgbuild-source-test.sh
	bash tests/repository-unreadable-commit-test.sh
	bash tests/scottland-portal-provider-test.sh
	bash tests/repository-scottland-source-test.sh
	bash tests/repository-strata-bootstrap-test.sh
	bash tests/install-git-preflight-test.sh
	bash tests/nvidia-recovery-test.sh

.PHONY: setup
setup:
	tools/setup-subproject
